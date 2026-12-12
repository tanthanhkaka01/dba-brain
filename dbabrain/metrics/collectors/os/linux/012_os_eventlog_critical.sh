#!/bin/bash
# OS_EVENTLOG_CRITICAL (Linux): the kernel log's known signals, and journald's error count as context.
#
# Graded since 2.1.0 (audit 20261211, Linux 4.4 and Windows (d) 7) - by what an entry says, not by
# how many entries there were: one class row each, counted over the last OS_EVENT_SIGNAL_WINDOW_SECONDS
# (3600, the metric's interval, so one storm is told in the hour it happens and not for a day),
# WARNING from one entry, CRITICAL from OS_EVENT_SIGNAL_CRITICAL_COUNT (10):
# - signal:storage     I/O errors, SCSI / NVMe timeouts and resets - the storage failing before the
#                      database reports it;
# - signal:filesystem  EXT4-fs errors, XFS corruption or shutdown, btrfs errors;
# - signal:hardware    machine checks, EDAC and "Hardware Error" lines;
# - signal:hung_task   tasks blocked for more than 120 s - a storage or kernel hang the database
#                      shows as frozen sessions.
# The `journal` row (priority err and above over OS_EVENTLOG_HOURS, 24) is LOGGING: twenty harmless
# application errors are not a finding, and one storage timeout is.
# A login outside the adm / systemd-journal groups gets an empty answer and exit 0 from journalctl:
# until 2.1.0 that read "no events, OK". The kernel log always holds this boot's first lines, so an
# empty answer to `journalctl -k -b -n 1` means it cannot be read: one LOGGING row says so, never OK.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
hours=${OS_EVENTLOG_HOURS:-24}
signal_window=${OS_EVENT_SIGNAL_WINDOW_SECONDS:-3600}
signal_critical=${OS_EVENT_SIGNAL_CRITICAL_COUNT:-10}
# Bounded for the same reason as the Windows variant: everything below is derived from the
# count, the newest timestamp and the top 3 units, and pulling the whole window to get them is
# what made the Windows one time out during a 26,000-event storm on 2026-08-09. Here the whole
# journal window also lands in a single shell variable, which is the same unbounded read one
# language over. `-n` bounds it at journald rather than after the fact, and returns the MOST
# RECENT entries, so a truncated read still describes now.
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
signal() {   # class, extended regex, what to do
  local found count status sample
  found=$(printf '%s\n' "$kernel" | grep -E -i -- "$2")
  count=$(printf '%s' "$found" | grep -c . || true)
  [ -n "$count" ] || count=0
  status=OK
  [ "$count" -ge 1 ] && status=WARNING
  [ "$count" -ge "$signal_critical" ] && status=CRITICAL
  if [ "$count" -gt 0 ]; then
    sample=$(printf '%s\n' "$found" | tail -n 1 | cut -c1-200)
    row "signal:$1" "$count" "$status" "$count kernel line(s) in the last ${signal_window}s, critical_from=$signal_critical, newest: $sample. $3"
  else
    row "signal:$1" 0 OK "No $1 signal in the kernel log over the last ${signal_window}s."
  fi
}
signal storage 'I/O error|blk_update_request|timing out command|rejecting I/O to offline device|SCSI error|(nvme|scsi|ata[0-9.]*).*(timeout|reset|abort)' \
  "Read the disk path (multipath, the hypervisor's datastore, the SAN) before the database reports the same error."
signal filesystem 'EXT4-fs error|EXT[234]-fs .*corrupt|XFS .*(corrupt|metadata I/O error|shut ?down)|BTRFS (error|critical)' \
  "Plan a filesystem check; OS_FILESYSTEM_HEALTH says whether it is already read-only."
signal hardware 'Hardware Error|Machine check|mce: |EDAC .*(CE|UE|error)' \
  "A memory, CPU or bus error reported by the hardware: tell whoever owns the host."
signal hung_task 'blocked for more than [0-9]+ seconds' \
  "Tasks stuck in the kernel, mostly on I/O: the database shows them as frozen sessions."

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
top=$(printf '%s\n' "$lines" | awk '{print $4}' | sed 's/\[[0-9]*\]:*$//' | sort | uniq -c | sort -nr | head -n 3 |
  awk '{printf "unit=%s count=%s; ", $2, $1}')
row journal "$count" LOGGING "window_hours=$hours, latest=$latest, top=$top$note, graded=no (the signal rows grade)"
printf ']\n'
