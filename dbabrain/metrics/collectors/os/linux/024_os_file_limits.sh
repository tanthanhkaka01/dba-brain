#!/bin/bash
# OS_FILE_LIMITS (Linux): the two limits a full disk is not - Brendan Gregg's Linux checklist,
# software resources: a filesystem out of inodes refuses new files with free space left, and a
# kernel out of file handles refuses every open(), a database's connections and data files with it.
#
# - one row per filesystem, "<mount> inodes": % of inodes used (df -iP), WARNING at 85, CRITICAL at 95 -
#   the thresholds OS_DISK_USAGE holds space to. A filesystem that allocates inodes as it goes
#   (btrfs: IUse% "-") has no limit to report and is left out.
# - file_handles: handles allocated as % of fs.file-max (/proc/sys/fs/file-nr), WARNING at 80,
#   CRITICAL at 90.
# OS_PROC_ROOT replaces /proc in the tests; nothing sets it on a host.
# Every comparison inside an awk print is in parentheses: awk reads `print x > y` as "write x to a
# file named y", which is how a first draft of 023 left a file named 0 in the login's home directory.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}

first=1
row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$2" "$3" "$4" "$(json_escape "$5")"
}

printf '['
# df -iP columns: filesystem, inodes, used, free, use%, mount point.
while read -r device inodes used free usedpct mount; do
  pct=${usedpct%\%}
  case "$pct" in ''|*[!0-9]*) continue ;; esac
  if [ "$pct" -ge 95 ]; then status=CRITICAL; elif [ "$pct" -ge 85 ]; then status=WARNING; else status=OK; fi
  row "$mount inodes" "$pct" percent "$status" "$mount has used $pct% of its inodes: used=$used, free=$free, total=$inodes, device=$device"
done < <(df -iP -x tmpfs -x devtmpfs -x overlay -x squashfs 2>/dev/null | tail -n +2)

if [ -r "$proc/sys/fs/file-nr" ]; then
  read -r allocated _ maximum < "$proc/sys/fs/file-nr"
  read -r pct status < <(awk -v a="$allocated" -v m="$maximum" 'BEGIN {
    p = (m > 0) ? a * 100 / m : 0
    printf "%.2f %s\n", p, (p >= 90 ? "CRITICAL" : (p >= 80 ? "WARNING" : "OK")) }')
  row file_handles "$pct" percent "$status" "file_handles allocated=$allocated of fs.file-max=$maximum ($pct%)"
else
  row file_handles UNKNOWN percent UNKNOWN "$proc/sys/fs/file-nr cannot be read."
fi
printf ']\n'
