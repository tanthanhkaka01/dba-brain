#!/bin/bash
# OS_PATCH_AGE (Linux): how long since the host last installed an update, and what waits.
#
# Patch currency is on every SRE and audit list (CIS, the vulnerability scans): a host that has not
# taken an update in months carries every fix published since, the database's OpenSSL and kernel
# included. dbabrain read the OS's name and whether a reboot is pending, never how old its packages are.
#
# - last_patch: days since a package was last installed or upgraded - dpkg's newest
#   /var/lib/dpkg/info/*.list (written for each package it installs) or rpm's newest INSTALLTIME.
#   WARNING at OS_PATCH_WARN_DAYS (45: a monthly cycle and its slack), CRITICAL at
#   OS_PATCH_CRITICAL_DAYS (90). Graded on the age, not on what waits: updates are published every day,
#   and a count graded would be WARNING on every host for ever.
# - pending_updates (Debian / Ubuntu): updates and security updates waiting, from update-notifier's
#   apt-check, else apt-get's simulated upgrade (no root, no lock); how old the package lists are, as
#   counts read from lists a week old are a week old. Reported, not graded. Other families: n/a.
# OS_NOW_EPOCH, OS_DPKG_INFO, OS_APT_CHECK, OS_APT_LISTS stand for the clock and the files in the tests;
# nothing sets them on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
now=${OS_NOW_EPOCH:-$(date +%s)}
warn_days=${OS_PATCH_WARN_DAYS:-45}
critical_days=${OS_PATCH_CRITICAL_DAYS:-90}
dpkg_info=${OS_DPKG_INFO:-/var/lib/dpkg/info}
apt_check=${OS_APT_CHECK:-/usr/lib/update-notifier/apt-check}
apt_lists=${OS_APT_LISTS:-/var/lib/apt/lists}

first=1
row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$2" "$3" "$4" "$(json_escape "$5")"
}
stamp() { date -u -d "@$1" '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || printf '%s' "$1"; }

printf '['
last=""
source=""
if [ -d "$dpkg_info" ]; then
  last=$(find "$dpkg_info" -maxdepth 1 -name '*.list' -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
  last=${last%%.*}
  source="dpkg ($dpkg_info)"
elif command -v rpm >/dev/null 2>&1; then
  last=$(rpm -qa --qf '%{INSTALLTIME}\n' 2>/dev/null | sort -n | tail -1)
  source="rpm"
fi
case "$last" in
  ''|*[!0-9]*)
    row last_patch UNKNOWN days UNKNOWN "No package database was readable (dpkg or rpm), so the last update cannot be dated." ;;
  *)
    days=$(( (now - last) / 86400 ))
    [ "$days" -lt 0 ] && days=0
    if [ "$days" -ge "$critical_days" ]; then status=CRITICAL
    elif [ "$days" -ge "$warn_days" ]; then status=WARNING
    else status=OK; fi
    row last_patch "$days" days "$status" "last_patch=$(stamp "$last"), days=$days, source=$source, warn_at_days=$warn_days, critical_at_days=$critical_days" ;;
esac

if [ -d "$dpkg_info" ]; then
  all=""; security=""; how=""
  if [ -x "$apt_check" ]; then
    counts=$("$apt_check" 2>&1 >/dev/null | tail -1)
    all=${counts%%;*}; security=${counts##*;}; how="apt-check"
  fi
  case "$all$security" in ''|*[!0-9]*)
    if command -v apt-get >/dev/null 2>&1; then
      simulated=$(apt-get -s -o Debug::NoLocking=1 upgrade 2>/dev/null | grep '^Inst ')
      all=$(printf '%s\n' "$simulated" | grep -c '^Inst ')
      security=$(printf '%s\n' "$simulated" | grep -ci 'security')
      how="apt-get -s upgrade"
    fi ;;
  esac
  lists=$(find "$apt_lists" -maxdepth 1 -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
  lists=${lists%%.*}
  lists_text="unknown"
  case "$lists" in ''|*[!0-9]*) ;; *) lists_text="$(stamp "$lists") ($(( (now - lists) / 86400 )) days old)" ;; esac
  case "$all$security" in
    ''|*[!0-9]*) row pending_updates n/a count OK "The updates waiting could not be counted (no apt-check, no apt-get)." ;;
    *) row pending_updates "$security" count OK "security=$security, all=$all, read_by=$how, package_lists=$lists_text" ;;
  esac
fi
printf ']\n'
