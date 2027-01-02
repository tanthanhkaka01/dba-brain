#!/bin/bash
# SECURITY_HOST_THREATS (Linux): what this host's own scanner found on it, and whether that is still there.
#
#   threat:<name>#<found, UTC>   one finding ClamAV wrote down (a line "... FOUND" of its logs); the value is what became of the file
#   scanner:<name>               a scanner that is here and whose findings are not read: said, and never taken for none
#   scanner:none                 nothing on this host looks for malware
#   threats                      how many findings, how many still stand, and what was asked
#
# Graded as on Windows (os/windows/038) - ERROR: the file ClamAV named is still there. WARNING: it is gone and was found less than
# HOST_THREAT_RECENT_SECONDS (86400) ago, or this login cannot see whether it is there. Older ones are LOGGING. ClamAV names a file and leaves
# it, unless it was told to move or remove it: so what became of a finding is asked of the file itself.
#
# Read: the lines "FOUND" of the logs in CLAMAV_LOGS (/var/log/clamav), HOST_THREAT_DAYS (30) back, the newest 200 of a file; a line without a
# time of its own is as old as its file. Not read: what rkhunter, chkrootkit, maldet, Defender for Endpoint, Sophos, ESET, CrowdStrike or
# SentinelOne found - each of them that is here is a row that says so. SCANNERS stands for the ones that are here in the tests, NOW for the time.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "${5:-LOGGING}" "$(json_escape "$4")"
}
clean() { printf '%s' "$1" | tr '|\t' '  '; }
has() {
  local one
  for one in "$@"; do
    case "$one" in /*) [ -e "$one" ] && return 0 ;; *) command -v "$one" >/dev/null 2>&1 && return 0 ;; esac
  done
  return 1
}
surely_gone() {
  # The nearest folder above the path that is there can be looked into: then the path is not there, and no closed door hides it.
  local place=$1
  while [ "$place" != "/" ] && [ "$place" != "." ] && [ ! -e "$place" ]; do place=$(dirname "$place"); done
  [ -d "$place" ] && [ -r "$place" ] && [ -x "$place" ]
}
now=${NOW:-$(date +%s)}; days=${HOST_THREAT_DAYS:-30}; recent=${HOST_THREAT_RECENT_SECONDS:-86400}
logs=${CLAMAV_LOGS:-/var/log/clamav}
me=$(id -un 2>/dev/null || echo unknown)
if [ -n "${SCANNERS+set}" ]; then here=" $SCANNERS "
else
  here=" "
  has clamscan clamdscan clamd "$logs" && here="${here}clamav "
  has rkhunter && here="${here}rkhunter "
  has chkrootkit && here="${here}chkrootkit "
  has maldet /usr/local/maldetect && here="${here}maldet "
  has mdatp && here="${here}mdatp "
  has savscan /opt/sophos-spl /opt/sophos-av && here="${here}sophos "
  has /opt/eset && here="${here}eset "
  has /opt/CrowdStrike/falconctl && here="${here}crowdstrike "
  has /opt/sentinelone && here="${here}sentinelone "
fi
count=0; standing=0; fresh=0; read_from=nothing; unread=""
declare -A seen
timed='^(.+) -> (.+): (.+) FOUND$'
plain='^(.+): (.+) FOUND$'
printf '['
case "$here" in *" clamav "*)
  if [ -d "$logs" ] && [ -r "$logs" ] && [ -x "$logs" ]; then
    read_from=ClamAV
    for file in "$logs"/*.log; do
      [ -f "$file" ] || continue
      if [ ! -r "$file" ]; then emit "threat" "unreadable" "unreadable" "a log of ClamAV is closed to $me: $(clean "$file")"; continue; fi
      written=$(stat -c %Y "$file" 2>/dev/null || echo "$now")
      while IFS= read -r line; do
        if [[ "$line" =~ $timed ]]; then when=${BASH_REMATCH[1]}; path=${BASH_REMATCH[2]}; name=${BASH_REMATCH[3]}
        elif [[ "$line" =~ $plain ]]; then when=""; path=${BASH_REMATCH[1]}; name=${BASH_REMATCH[2]}
        else continue; fi
        since=""; [ -n "$when" ] && since=$(date -d "$when" +%s 2>/dev/null)
        [ -n "$since" ] || since=$written
        age=$((now - since))
        [ "$age" -le $((days * 86400)) ] || continue
        if [ -e "$path" ]; then there=yes; became="found, still there"; status=ERROR; standing=$((standing + 1))
          detail="it is still on this host: look at it there, and take the host off the network if it ran"
        elif surely_gone "$path"; then
          there=no; became="found, gone since"; detail="the file is not there any more; how it came here, and whether it ran before, is still to be asked"
          if [ "$age" -lt "$recent" ]; then status=WARNING; fresh=$((fresh + 1)); else status=LOGGING; fi
        else there="not seen"; became="found, not seen by this login"; status=WARNING
          detail="$me cannot look into its folder: whether it is still there is asked as root"
        fi
        found=$(date -u -d "@$since" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo 'not known')
        item="threat:$(clean "$name")#$found"
        if [ -n "${seen[$item]:-}" ]; then seen[$item]=$((seen[$item] + 1)); item="$item#${seen[$item]}"; else seen[$item]=1; fi
        count=$((count + 1))
        emit "$item" "$became" "threat" "kind=finding | what=$(clean "$name") | became=$became | stands=$([ "$status" = ERROR ] && echo yes || echo no) | found=$found | where=$(clean "$path") | still_there=$there | read_from=ClamAV, $(clean "$file") | detail=$detail" "$status"
      done < <(grep -a ' FOUND$' "$file" 2>/dev/null | tail -n 200)
    done
  else emit "threat" "unreadable" "unreadable" "the logs of ClamAV are not read: $(clean "$logs") is not there, or closed to $me"
  fi ;;
esac
for name in $here; do
  [ "$name" = clamav ] && continue
  unread="$unread${unread:+, }$name"
  emit "scanner:$name" "not read" "unreadable" "what $name found is not read here: ask its own report"
done
[ "$here" = " " ] || [ -z "${here// /}" ] && emit "scanner:none" "none found" "scanner" "kind=scanner | what=none | became=none found | detail=no scanner is installed: nothing looks for malware on this host"
emit "threats" "$count" "summary" "still_standing=$standing | gone_and_recent=$fresh | recent_seconds=$recent | days_read=$days | read_from=$read_from | not_read=${unread:-nothing} | account=$me"
printf ']\n'
