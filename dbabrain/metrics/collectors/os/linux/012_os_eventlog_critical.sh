#!/bin/bash
# OS_EVENTLOG_CRITICAL (Linux): the kernel log's known signals, and journald's error count as context.
#
# Graded since 2.1.0 - by what an entry says, not by how many entries there were: one class row each,
# counted over the last OS_EVENT_SIGNAL_WINDOW_SECONDS (3600, the metric's interval, so one storm is
# told in the hour it happens and not for a day), WARNING from one entry, CRITICAL from
# OS_EVENT_SIGNAL_CRITICAL_COUNT (10):
# - signal:storage     I/O errors, SCSI / NVMe timeouts and resets - the storage failing before the
#                      database reports it;
# - signal:filesystem  EXT4-fs errors, XFS corruption or shutdown, btrfs errors;
# - signal:hardware    machine checks, EDAC and "Hardware Error" lines;
# - signal:hung_task   tasks blocked for more than 120 s - a storage or kernel hang the database
#                      shows as frozen sessions.
# - signal:app_crash   a program that ended on a fault: the kernel's segfault / trap lines (written at info,
#                      which the read of its warnings above leaves out), systemd-coredump's "dumped core", and systemd's
#                      "Main process exited" on SEGV, ABRT, BUS, ILL, FPE or SYS. One crash is written by up to all
#                      three: the kernel's and the core dump's are one by process id, a unit's line has no id of
#                      its process, so the value is the larger of the two counts, never their sum.
# A damaged medium does not heal (once: 492 "has a bad block" events in a day on a Windows host, SQL Server's
# read of a backup failing with OS error 23, and every hourly run OK because the storm was more than an hour
# old). A LASTING signal - a medium error the disk could not recover (SCSI sense Medium Error / Unrecovered
# read error, the block layer's "critical medium error", ATA { UNC }) or a filesystem that found its own
# structure corrupt (EXT2/3/4-fs error or corruption, XFS corruption, btrfs corruption and checksum failures) -
# is read again over OS_EVENT_LASTING_WINDOW_SECONDS (86400): one is CRITICAL in every run while it is in that
# window, and those older than the hour are added to the row's value. A plain I/O error, a timeout or a reset
# is a path problem that can clear, and stays hour-only. The lasting read is the kernel's lines of every boot
# the journal keeps (_TRANSPORT=kernel, not -k, which implies this boot only): a disk that went bad yesterday
# is no better for a reboot this morning. A journal kept in memory only (no /var/log/journal) has this boot
# alone. A storage signal names the device the way the kernel logged it (sdb, nvme0n1, dm-3), which says
# nothing of /data - so its row names what each such device holds, read from the host at run time (lsblk, every
# partition under it): " disks: sdb = /data + /backup". Nothing about the host is in this file.
# OS_DISK_VOLUMES_FIXTURE names a JSON object {"<device>": ["/data", ...]} that stands for the host's devices
# in the tests (a device not in it is one the host does not have). The `journal` row (priority err and above
# over OS_EVENTLOG_HOURS, 24) is LOGGING: twenty harmless application errors are not a finding, and one storage
# timeout is. A login outside the adm / systemd-journal groups gets an empty answer and exit 0 from journalctl:
# until 2.1.0 that read "no events, OK". The kernel log always holds this boot's first lines, so an empty
# answer to `journalctl -k -b -n 1` means it cannot be read: one LOGGING row says so, never OK.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
hours=${OS_EVENTLOG_HOURS:-24}
signal_window=${OS_EVENT_SIGNAL_WINDOW_SECONDS:-3600}
signal_critical=${OS_EVENT_SIGNAL_CRITICAL_COUNT:-10}
lasting_window=${OS_EVENT_LASTING_WINDOW_SECONDS:-86400}
# Bounded for the same reason as the Windows variant: everything below is derived from the
# count, the newest timestamp and the top 3 units, and pulling the whole window to get them is
# what made the Windows one time out during a 26,000-event storm. Here the whole journal
# window also lands in a single shell variable, which is the same unbounded read one language
# over. `-n` bounds it at journald rather than after the fact, and returns the MOST RECENT
# entries, so a truncated read still describes now.
max_events=${OS_EVENTLOG_MAX_EVENTS:-500}

first=1
row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"events","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$3" "$(json_escape "$4")"
}

if ! command -v journalctl >/dev/null 2>&1; then
  printf '[{"metric_item":"journal","metric_value":"UNKNOWN","metric_unit":"events","status":"UNKNOWN","message":"journalctl is not available on this host."}]\n'
  exit 0
fi

printf '['
if [ -z "$(journalctl -k -b -n 1 --no-pager -o cat 2>/dev/null)" ]; then
  row journal n/a LOGGING "not read: the system journal cannot be read by this login (journalctl -k -b gave nothing; it needs the adm or systemd-journal group, which dbabrain does not set up) - errors and kernel signals are not counted, which is not the same as none."
  printf ']\n'
  exit 0
fi

# The kernel's warnings and worse in the signal window, newest max_events.
kernel=$(journalctl -k -p 4 --since "-${signal_window}s" -n "$max_events" --no-pager -o cat 2>/dev/null)
# What stays broken once logged. "Medium Error" also matches the block layer's "critical medium error"
# (grep -i); { UNC } is ATA's uncorrectable-data bit. "corrupt [1-9]" is btrfs's error counter, which
# its "errs: ... corrupt 0" lines also print.
lasting_storage='Medium Error|Unrecovered read error|\{[^}]*UNC[^}]*\}'
lasting_filesystem='EXT[234]-fs error|EXT[234]-fs .*corrupt|XFS .*corrupt|BTRFS .*(corrupt( [1-9]| leaf| node)|csum failed)'
# Filtered before it is bounded: a day of other kernel warnings must not crowd a bad block out of the
# newest max_events (the Windows variant asks by id for the same reason). In UTC with its time, to
# tell the lines older than the hour from the rest and to say when the newest was written.
lasting=$(journalctl _TRANSPORT=kernel -p 4 --utc --since "-${lasting_window}s" --no-pager -o short-iso 2>/dev/null |
  grep -E -i -- "$lasting_storage|$lasting_filesystem" | tail -n "$max_events")
lasting_total=$(printf '%s' "$lasting" | grep -c . || true)
[ -n "$lasting_total" ] || lasting_total=0
signal_since=$(date -u -d "@$(( $(date -u +%s) - signal_window ))" +%Y-%m-%dT%H:%M:%S)
# " disks: sdb = /data; sdc = no mounted filesystem" for every device the given lines name - the kernel's
# own device naming, not a host's (a partition, sdb1 or nvme0n1p2, is read as its disk) - or nothing when
# they name none. Never silent about a read that failed. No comma in it: a metric message is
# comma-separated key=value pairs.
disk_note() {   # kernel lines
  local devs dev json entry held named out
  devs=$(printf '%s\n' "$1" | grep -o -E '\b(sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+|dm-[0-9]+)' | sort -u)
  [ -n "$devs" ] || return 0
  if [ -n "$OS_DISK_VOLUMES_FIXTURE" ]; then
    if ! json=$(cat -- "$OS_DISK_VOLUMES_FIXTURE" 2>&1); then
      printf ' disks: not read - %s' "$(printf '%s' "$json" | tr -s '\r\n\t ' ' ' | tr ',' ';' | cut -c1-180)"
      return 0
    fi
  elif ! command -v lsblk >/dev/null 2>&1; then
    printf ' disks: not read - lsblk is not available on this host'
    return 0
  fi
  named=""
  for dev in $devs; do
    if [ -n "$OS_DISK_VOLUMES_FIXTURE" ]; then
      entry=$(printf '%s' "$json" | tr -d '\r\n' | grep -o -E "\"$dev\"[[:space:]]*:[[:space:]]*\[[^]]*\]")
      if [ -z "$entry" ]; then
        held="not on this host now"
      else
        held=$(printf '%s' "${entry#*\[}" | grep -o '"[^"]*"' | tr -d '"' | awk '{ printf "%s%s", (n++ ? " + " : ""), $0 }')
      fi
    elif [ ! -b "/dev/$dev" ]; then
      held="not on this host now"
    else
      if ! out=$(lsblk -nr -o NAME,MOUNTPOINT "/dev/$dev" 2>&1); then
        printf ' disks: not read - %s' "$(printf '%s' "$out" | tr -s '\r\n\t ' ' ' | tr ',' ';' | cut -c1-180)"
        return 0
      fi
      held=$(printf '%s\n' "$out" | awk 'NF >= 2 && !seen[$2]++ { printf "%s%s", (n++ ? " + " : ""), $2 }')
    fi
    [ -n "$held" ] || held="no mounted filesystem"
    named="${named:+$named; }$dev = $held"
  done
  printf ' disks: %s' "$(printf '%s' "$named" | tr ',' ';')"
}
signal() {   # class, extended regex, what to do[, lasting regex, what to do about a lasting one]
  local pattern found count status sample kept kept_count older newest floor note disks
  pattern=$2
  [ -n "$4" ] && pattern="$2|$4"
  found=$(printf '%s\n' "$kernel" | grep -E -i -- "$pattern")
  count=$(printf '%s' "$found" | grep -c . || true)
  [ -n "$count" ] || count=0
  status=OK
  [ "$count" -ge 1 ] && status=WARNING
  [ "$count" -ge "$signal_critical" ] && status=CRITICAL
  older=0
  note=""
  if [ -n "$4" ]; then
    kept=$(printf '%s\n' "$lasting" | grep -E -i -- "$4")
    kept_count=$(printf '%s' "$kept" | grep -c . || true)
    [ -n "$kept_count" ] || kept_count=0
  fi
  # Which filesystems the devices these lines name hold - said once, after the first excerpt the row prints.
  # The lasting lines without the time, host and "kernel:" in front: a host name is no device.
  disks=""
  [ "$1" = storage ] && disks=$(disk_note "$found
$(printf '%s\n' "$kept" | cut -d' ' -f4-)")
  if [ -n "$4" ]; then
    if [ "$kept_count" -gt 0 ]; then
      status=CRITICAL
      older=$(printf '%s\n' "$kept" | awk -v since="$signal_since" 'substr($1, 1, 19) < since' | grep -c . || true)
      [ -n "$older" ] || older=0
      newest=$(printf '%s\n' "$kept" | tail -n 1)
      floor=""
      # A capped read is not the window: it says how far back the lines it did read go.
      [ "$lasting_total" -ge "$max_events" ] &&
        floor=" (at least: the newest $max_events read, back to $(printf '%s\n' "$lasting" | head -n 1 | cut -c1-19)Z)"
      note=" Lasting: $kept_count event(s)$floor in the last ${lasting_window}s, newest_at=$(printf '%s' "$newest" | cut -c1-19)Z $(printf '%s' "$newest" | cut -d' ' -f4- | cut -c1-200)"
      [ "$count" -gt 0 ] || note="$note$disks"
      note="$note - CRITICAL while one is in that window. Next: $5."
    fi
  fi
  if [ "$count" -gt 0 ]; then
    sample=$(printf '%s\n' "$found" | tail -n 1 | cut -c1-200)
    row "signal:$1" "$((count + older))" "$status" "$count kernel line(s) in the last ${signal_window}s, critical_from=$signal_critical, newest: $sample$disks. $3$note"
  elif [ -n "$note" ]; then
    # A lasting line inside the hour the hour's own read missed (written between the two reads) is
    # still one: the value is never 0 on a CRITICAL row.
    [ "$older" -gt 0 ] || older=$kept_count
    row "signal:$1" "$older" "$status" "0 event(s) in the last ${signal_window}s.$note"
  else
    row "signal:$1" 0 OK "No $1 signal in the kernel log over the last ${signal_window}s."
  fi
}
signal storage 'I/O error|blk_update_request|timing out command|rejecting I/O to offline device|SCSI error|(nvme|scsi|ata[0-9.]*).*(timeout|reset|abort)' \
  "Read the disk path (multipath, the hypervisor's datastore, the SAN) before the database reports the same error." \
  "$lasting_storage" \
  "the disk could not read back what it holds and a damaged medium does not heal - move the data off it (SQL Server: DBCC CHECKDB the databases on it) and have the disk replaced"
signal filesystem 'EXT4-fs error|EXT[234]-fs .*corrupt|XFS .*(corrupt|metadata I/O error|shut ?down)|BTRFS (error|critical)' \
  "Plan a filesystem check; OS_FILESYSTEM_HEALTH says whether it is already read-only." \
  "$lasting_filesystem" \
  "the filesystem found its own structure corrupt and it stays so until fsck (xfs_repair, btrfs check) repairs it - plan the check; OS_FILESYSTEM_HEALTH says whether it is already read-only"
signal hardware 'Hardware Error|Machine check|mce: |EDAC .*(CE|UE|error)' \
  "A memory, CPU or bus error reported by the hardware: tell whoever owns the host."
signal hung_task 'blocked for more than [0-9]+ seconds' \
  "Tasks stuck in the kernel, mostly on I/O: the database shows them as frozen sessions."

crash_lines=$(journalctl _TRANSPORT=kernel + SYSLOG_IDENTIFIER=systemd-coredump + _PID=1 --since "-${signal_window}s" --no-pager -o cat 2>/dev/null |
  grep -E -- '\[[0-9]+\]:? (segfault at|general protection|trap )|^Process [0-9]+ \(.*dumped core|: Main process exited, code=(dumped|killed), status=[0-9]+/(ILL|TRAP|ABRT|BUS|FPE|SEGV|SYS)' |
  tail -n "$max_events")
crash_programs=$(printf '%s\n' "$crash_lines" | sed -nE \
  -e 's/^(traps: )?(.+)\[([0-9]+)\]:? (segfault at|general protection|trap ).*/\3 \2/p' \
  -e 's/^Process ([0-9]+) \((.+)\) of user .*dumped core.*/\1 \2/p' | sort -u -k1,1 | cut -d' ' -f2-)
crash_units=$(printf '%s\n' "$crash_lines" | sed -nE 's/^(.+): Main process exited, code=.*status=[0-9]+\/([A-Z]+).*/\1 \2/p')
# "mysqld x3; postgres x1", the five most frequent. No comma in it: a metric message is key=value pairs.
crash_top() { printf '%s\n' "$1" | grep . | sort | uniq -c | sort -nr | head -n 5 | sed -E 's/^ *([0-9]+) (.*)$/\2 x\1/' | tr ',' ';' | awk '{ printf "%s%s", (n++ ? "; " : ""), $0 }'; }
crash_count=$(printf '%s' "$crash_programs" | grep -c . || true)
unit_count=$(printf '%s' "$crash_units" | grep -c . || true)
[ "$unit_count" -gt "$crash_count" ] && crash_count=$unit_count
if [ "$crash_count" -gt 0 ]; then
  status=WARNING
  [ "$crash_count" -ge "$signal_critical" ] && status=CRITICAL
  crashed=$(crash_top "$crash_programs")
  units=$(crash_top "$crash_units")
  row signal:app_crash "$crash_count" "$status" "$crash_count crash(es) in the last ${signal_window}s, critical_from=$signal_critical, crashed=${crashed:-not named}, units=${units:-none}. Next: a program ended on a fault - when it keeps crashing read what changed on the host just before the first one (an update; a driver; a new build); coredumpctl list names each one."
else
  row signal:app_crash 0 OK "No app_crash signal in the journal over the last ${signal_window}s."
fi

lines=$(journalctl -p 3 --since "-${hours}h" -n "$max_events" --no-pager -o short-iso 2>/dev/null)
count=$(printf '%s' "$lines" | grep -c . || true)
[ -n "$count" ] || count=0

if [ "$count" -eq 0 ]; then
  row journal 0 OK "No error or higher journal events over the last $hours hours."
  printf ']\n'
  exit 0
fi

if [ "$count" -ge "$max_events" ]; then
  note=", truncated=yes, cap=$max_events, count_is_a_floor=yes (top ranks the newest $max_events only)"
else
  note=", truncated=no"
fi
latest=$(printf '%s\n' "$lines" | tail -n 1 | awk '{print $1}')
# short-iso: the time, the host, the program with its number, and then what it said - whose first word stood here as the program.
top=$(printf '%s\n' "$lines" | awk '{print $3}' | sed 's/\[[0-9]*\]:*$//' | sort | uniq -c | sort -nr | head -n 3 |
  awk '{printf "unit=%s count=%s; ", $2, $1}')
row journal "$count" LOGGING "window_hours=$hours, latest=$latest, top=$top$note, graded=no (the signal rows grade)"
printf ']\n'
