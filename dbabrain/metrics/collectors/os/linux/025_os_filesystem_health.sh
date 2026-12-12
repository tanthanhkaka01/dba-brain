#!/bin/bash
# OS_FILESYSTEM_HEALTH (Linux): a filesystem the kernel turned read-only, and the errors it counted.
#
# ext4 and xfs are mounted errors=remount-ro (Ubuntu's default for /) or shut down on an I/O or
# metadata error: from that moment every write fails - the database's data files, its log, its
# temp files - while df still shows free space and OS_DISK_USAGE stays green. It is the first line
# of every Linux disk-failure runbook ("is it mounted ro?"), and nothing dbabrain read showed it.
#
# - one row per block filesystem mounted (ext2/3/4, xfs, btrfs, jfs, f2fs, zfs; read from
#   /proc/mounts, a mount point once): value rw / ro. ro is CRITICAL, unless the mount point is
#   listed in OS_RO_MOUNTS_EXPECTED (space or comma separated) - a mount made read-only on purpose.
# - ext4 counts the errors it met since the filesystem was made (/sys/fs/ext4/<dev>/errors_count,
#   kept in the superblock): any is WARNING on a mount still rw, with the first and last error's
#   time - the disk to replace or the fsck to plan before it turns read-only.
# - no block filesystem at all (a container) is one OK row.
# - a mount /etc/fstab asks for that is not mounted (2.1.0, audit 20261211 Linux 3 #9): WARNING,
#   CRITICAL when OS_REQUIRED_MOUNTS (space or comma separated) names it - a data, log or backup
#   mount gone means the database writes to the directory beneath it, on /. Entries marked noauto,
#   swap and the kernel's own (proc, sysfs ...) are not expected to be mounted. Read only: fstab is
#   world-readable.
# OS_PROC_ROOT, OS_SYS_ROOT and OS_ETC_ROOT replace /proc, /sys and /etc in the tests; nothing sets
# them on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
sys=${OS_SYS_ROOT:-/sys}
etc=${OS_ETC_ROOT:-/etc}
required=" $(printf '%s' "${OS_REQUIRED_MOUNTS:-}" | tr ',' ' ') "
expected=" $(printf '%s' "${OS_RO_MOUNTS_EXPECTED:-}" | tr ',' ' ') "

first=1
row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$2" "$3" "$4" "$(json_escape "$5")"
}
when() { [ -n "$1" ] && [ "$1" != 0 ] && date -u -d "@$1" '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || printf 'none'; }

printf '['
seen=" "
count=0
[ -r "$proc/mounts" ] || row filesystems UNKNOWN mode UNKNOWN "$proc/mounts cannot be read."
[ -r "$proc/mounts" ] && while read -r device mount fstype options _; do
  case "$fstype" in ext2|ext3|ext4|xfs|btrfs|jfs|f2fs|zfs) ;; *) continue ;; esac
  mount=$(printf '%b' "$mount")             # /proc/mounts writes a space in a path as \040
  case "$seen" in *" $mount "*) continue ;; esac
  seen="$seen$mount "
  count=$((count + 1))
  mode=rw
  case ",$options," in *,ro,*) mode=ro ;; esac
  errors=""
  detail=""
  if [ "$fstype" = ext4 ]; then
    name=$(basename "$(readlink -f "$device" 2>/dev/null || printf '%s' "$device")")
    if [ -r "$sys/fs/ext4/$name/errors_count" ]; then
      errors=$(cat "$sys/fs/ext4/$name/errors_count" 2>/dev/null)
      detail=", errors_count=$errors, first_error=$(when "$(cat "$sys/fs/ext4/$name/first_error_time" 2>/dev/null)"), last_error=$(when "$(cat "$sys/fs/ext4/$name/last_error_time" 2>/dev/null)")"
    fi
  fi
  case "$errors" in ''|*[!0-9]*) errors=0 ;; esac
  if [ "$mode" = ro ]; then
    case "$expected" in
      *" $mount "*) status=OK; why="read-only as OS_RO_MOUNTS_EXPECTED states" ;;
      *) status=CRITICAL; why="mounted read-only: every write to it fails - the kernel log (journalctl -k) says which error turned it" ;;
    esac
  elif [ "$errors" -gt 0 ]; then
    status=WARNING; why="the filesystem has met $errors error(s): read the kernel log and the disk before it turns read-only"
  else
    status=OK; why="writable"
  fi
  row "$mount" "$mode" mode "$status" "mount=$mount, device=$device, fstype=$fstype, mode=$mode$detail: $why"
done < "$proc/mounts"
if [ "$count" -eq 0 ] && [ -r "$proc/mounts" ]; then
  row filesystems none mode OK "No block filesystem is mounted here (a container's overlay root): nothing to read."
fi

if [ -r "$etc/fstab" ] && [ -r "$proc/mounts" ]; then
  mounted=" $(awk '{ print $2 }' "$proc/mounts" | while IFS= read -r m; do printf '%b ' "$m"; done)"
  while read -r device mount fstype options _; do
    case "$device" in ''|'#'*) continue ;; esac
    case "$mount" in /*) ;; *) continue ;; esac            # swap, none
    case "$fstype" in swap|proc|sysfs|devpts|devtmpfs|tmpfs|cgroup*|securityfs|debugfs|tracefs|mqueue|hugetlbfs|efivarfs|binfmt_misc|autofs) continue ;; esac
    case ",$options," in *,noauto,*) continue ;; esac
    mount=$(printf '%b' "$mount")
    case "$mounted" in *" $mount "*) continue ;; esac
    case "$required" in
      *" $mount "*) status=CRITICAL; why="OS_REQUIRED_MOUNTS names it" ;;
      *) status=WARNING; why="what is written under it lands on the filesystem beneath" ;;
    esac
    row "$mount" missing mode "$status" "mount=$mount, device=$device, fstype=$fstype: /etc/fstab mounts it at boot and it is not mounted now - $why"
  done < "$etc/fstab"
fi
printf ']\n'
