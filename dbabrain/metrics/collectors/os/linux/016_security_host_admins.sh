#!/bin/bash
# SECURITY_HOST_ADMINS (Linux): who can be root on this host, as the host itself says it.
#
# Why: a database's own files open on another machine, so whoever gets onto the host as root can take them. This read four groups by
# name (sudo, wheel, admin, docker) until 2.10.0, and root's own keys. It did not see an account in "lxd", which beside the package
# that installs it is root without a password; nor a rule of sudoers given to an account by its name; nor a key of any account but
# root. No group, account or path of an estate is written here now:
#
#   account:<name>              every account with a login shell (/etc/shells); the value is the shell
#   password:<name>             set, locked or none, for each of those
#   uid0:<name>                 every account with uid 0
#   sudo:<name>                 what sudo itself answers that the account may run ("sudo -l -U"), groups and aliases followed by it.
#   sudo:%<group>               a rule for a group none of whose members this host knows (a domain's), from the files sudo reads
#   socket:<group>:<name>       a member of a group that may write to a socket of root's: the message names the socket. docker's and
#                               lxd's give root to whoever writes to them; another's may give less, so it says what, not "root"
#   group:<group>:<name>        members of the groups HOST_ADMIN_GROUPS names, for what a host does not say by itself. None as shipped
#   sshd:PermitRootLogin        the effective value (sshd -T), else the first one in sshd_config
#   sshd:PasswordAuthentication
#   key:<name>:<fingerprint>    each key that opens an account, from the files sshd names for that account; never the key itself
#
# Every item is "<section>:<name>". A section that cannot be read is ONE row with metric_unit "unreadable", the section as its item and
# the reason as its message - never a missing row: the change alert skips a section that was unreadable on either read, so losing
# access to a file is never reported as "every key was removed". The row "sections" names what this read is made of: a section the
# read before did not have is a baseline, not news.
#
# Most of it takes root (cmd_access.run_as). Status is always OK: an inventory. What alerts is a CHANGE between two reads, the store
# metric SECURITY_HOST_ADMINS_CHANGE. OS_PROC_ROOT and OS_ETC_ROOT stand for /proc and /etc in the tests; nothing sets them on a host.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"OK","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$(json_escape "$4")"
}
export LC_ALL=C
proc=${OS_PROC_ROOT:-/proc}
etc=${OS_ETC_ROOT:-/etc}
me=$(id -un 2>/dev/null || echo unknown)
# Root, or sudo with no password: the only two ways this reads a root-only file. Never a prompt.
as_root() {
  if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo -n "$@"; fi 2>/dev/null
}
can_root=no
if [ "$(id -u)" -eq 0 ]; then can_root=yes
elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then can_root=yes
fi
need="takes root: $me is not root and sudo without a password is not allowed (cmd_access.run_as)"
passwd=$(getent passwd 2>/dev/null)

printf '['
# What the read was made with, so the page can say it: always present, never compared.
emit "read_as" "$me" "summary" \
  "account=$me, signed_in_as=${SUDO_USER:-$me}, root_access=$can_root"
emit "sections" "account|password|uid0|sudo|socket|sshd|key${HOST_ADMIN_GROUPS:+|group}" "summary" "what this read is made of"

# --- accounts ------------------------------------------------------------------------------------
# A shell of /etc/shells is one that lets somebody in; some hosts list nologin among them.
people=$(printf '%s\n' "$passwd" | awk -F: -v shells="$(sed 's/#.*//' "$etc/shells" 2>/dev/null | tr '\n' ' ')" '
  BEGIN { n = split(shells, each, " "); for (i = 1; i <= n; i++) if (each[i] !~ /\/(nologin|false)$/) lets[each[i]] = 1; lets["/bin/sh"] = 1 }
  NF >= 7 { shell = ($7 == "" ? "/bin/sh" : $7); if (shell in lets) print $1 ":" $3 ":" shell ":" $6 }')
shadow=""; [ "$can_root" = yes ] && shadow=$(as_root getent shadow)
# set, locked or none, and how old: the third field of shadow is the day it was given, counted from 1970. Never the hash.
password_of() {
  [ -n "$shadow" ] || { echo "not read|"; return; }
  printf '%s\n' "$shadow" | awk -F: -v a="$1" -v today="$(( $(date +%s) / 86400 ))" '
    $1 == a { print ($2 == "" ? "none" : $2 ~ /^[!*]/ ? "locked" : "set") "|" ($3 > 0 ? today - $3 : ""); found = 1; exit } END { if (!found) print "none stated|" }'
}
while IFS=: read -r name uid shell home; do
  [ -n "$name" ] || continue
  said=$(password_of "$name")
  emit "account:$name" "$shell" "account" "account=$name, uid=$uid, home=$home, shell=$shell, password=${said%|*}, password_days=${said#*|}"
done <<EOT
$people
EOT
while IFS=: read -r name _ uid _; do
  [ "$uid" = 0 ] && emit "uid0:$name" "uid 0" "account" "account=$name, uid=0"
done <<EOT
$passwd
EOT
if [ -n "$shadow" ]; then
  while IFS=: read -r name _; do
    [ -n "$name" ] || continue
    said=$(password_of "$name")
    emit "password:$name" "${said%|*}" "account" "account=$name, a password that is locked opens nothing; a key still does"
  done <<EOT
$people
EOT
else
  emit "password" "unreadable" "unreadable" "whether an account's password is set or locked $need"
fi

# --- sudo ----------------------------------------------------------------------------------------
if ! command -v sudo >/dev/null 2>&1; then
  emit "sudo_installed" "no" "summary" "no sudo on this host"
elif [ "$can_root" != yes ]; then
  emit "sudo" "unreadable" "unreadable" "what sudo lets each account run $need"
else
  while IFS=: read -r name _ uid _; do
    { [ -n "$name" ] && [ "$uid" != 0 ]; } || continue
    rules=$(as_root sudo -l -U "$name" </dev/null | sed -n '/may run the following commands/,$p' | sed '1d; s/^[[:space:]]*//; /^$/d')
    [ -n "$rules" ] || continue
    said=$(printf '%s\n' "$rules" | awk '{ line = line (NR > 1 ? "; " : "") $0 } END { if (length(line) > 400) line = substr(line, 1, 400) " ..."; print line }')
    emit "sudo:$name" "$said" "rule" "account=$name, without_a_password=$(printf '%s' "$rules" | grep -q NOPASSWD && echo yes || echo no)"
  done <<EOT
$passwd
EOT
  # A group none of whose members is known here is asked for by no account above: its rule is told by the group.
  while IFS= read -r file; do
    [ -n "$file" ] || continue
    while read -r who rule; do
      case "$who" in
        %*) group=${who#%}; group=${group#\"}; group=${group%\"}
            entry=$(getent group "${group#\#}" 2>/dev/null)
            gid=$(printf '%s' "$entry" | cut -d: -f3)
            [ -n "$(printf '%s' "$entry" | cut -d: -f4)" ] && continue
            [ -n "$gid" ] && printf '%s\n' "$passwd" | awk -F: -v g="$gid" '$4 == g { found = 1 } END { exit !found }' && continue
            [ -n "$entry" ] && known="no account is in it" || known="this host does not know it: a domain's, or left over" ;;
        +*) known="a netgroup: its members are not listed here" ;;
        *) continue ;;
      esac
      emit "sudo:$who" "$rule" "rule" "group=$who, $known, file=$file"
    done <<EOT
$(as_root cat "$file" | awk '{ while (sub(/\\$/, "")) { if ((getline more) <= 0) break; $0 = $0 more } } /^[ \t]*[%+]/ { gsub(/[ \t]+/, " "); print }')
EOT
  done <<EOT
$(as_root visudo -c 2>/dev/null | sed -n 's/^\(\/.*\): parsed OK$/\1/p')
EOT
fi

# --- groups that write to a socket of root's -------------------------------------------------------
# /proc/net/unix lists the sockets that listen (flag 00010000), for every login. One everybody may write to tells nobody apart.
told=" "
while IFS= read -r path; do
  case "$path" in /*) ;; *) continue ;; esac
  read -r owner group mode <<EOT
$(stat -L -c '%u %G %a' "$path" 2>/dev/null)
EOT
  [ "${owner:-}" = 0 ] || continue
  [ "$group" != root ] || continue
  bits=$(printf '%03d' "$((10#${mode:-0} % 1000))")
  case "${bits:1:1}" in 2|3|6|7) ;; *) continue ;; esac
  case "${bits:2:1}" in 2|3|6|7) continue ;; esac
  entry=$(getent group "$group" 2>/dev/null)
  gid=$(printf '%s' "$entry" | cut -d: -f3)
  for member in $( { printf '%s' "$entry" | cut -d: -f4 | tr ',' '\n'; printf '%s\n' "$passwd" | awk -F: -v g="$gid" 'g != "" && $4 == g { print $1 }'; } | sed '/^$/d' | sort -u); do
    case "$told" in *" $group:$member "*) continue ;; esac
    told="$told$group:$member "
    emit "socket:$group:$member" "member" "account" "group=$group, account=$member, may_write_to=$path, which root listens on"
  done
done <<EOT
$(awk '$4 == "00010000" { path = $8; for (i = 9; i <= NF; i++) path = path " " $i; if (path != "") print path }' "$proc/net/unix" 2>/dev/null | sort -u)
EOT

for group in ${HOST_ADMIN_GROUPS:-}; do
  entry=$(getent group "$group" 2>/dev/null) || continue
  gid=$(printf '%s' "$entry" | cut -d: -f3)
  # Listed members, and the accounts whose primary group it is (they are not in the member list).
  for member in $( { printf '%s' "$entry" | cut -d: -f4 | tr ',' '\n'; printf '%s\n' "$passwd" | awk -F: -v g="$gid" '$4 == g { print $1 }'; } | sed '/^$/d' | sort -u); do
    emit "group:$group:$member" "member" "account" "group=$group, gid=$gid, account=$member"
  done
done

# --- sshd ----------------------------------------------------------------------------------------
sshd_bin=$(command -v sshd 2>/dev/null || ls /usr/sbin/sshd 2>/dev/null)
effective=""
[ "$can_root" = yes ] && [ -n "$sshd_bin" ] && effective=$(as_root "$sshd_bin" -T)
# The files, as sshd reads them: first value wins, an Include is read where it stands, and anything after the first Match belongs to
# that Match. One that may not be read is told by name ("!unread <file>"): what it says may stand before what is shown.
sshd_files() {
  local file="$1" line keyword rest one included
  [ -r "$file" ] || { printf '!unread %s\n' "$file"; return 1; }
  while IFS= read -r line || [ -n "$line" ]; do
    line=$(printf '%s' "$line" | sed 's/^[[:space:]]*//; s/[[:space:]]*#.*$//')
    [ -n "$line" ] || continue
    keyword=$(printf '%s' "$line" | awk '{print tolower($1)}')
    rest=$(printf '%s' "$line" | sed 's/^[^[:space:]=]*[[:space:]=]*//')
    case "$keyword" in
      match) return 0 ;;
      include)
        for included in $rest; do
          case "$included" in /*) ;; *) included="$etc/ssh/$included" ;; esac
          for one in $included; do [ -f "$one" ] && sshd_files "$one"; done
        done ;;
      *) printf '%s %s\n' "$keyword" "$rest" ;;
    esac
  done < "$file"
}
if [ -n "$effective" ]; then
  for keyword in PermitRootLogin PasswordAuthentication; do
    value=$(printf '%s\n' "$effective" | awk -v k="$(printf '%s' "$keyword" | tr 'A-Z' 'a-z')" 'tolower($1) == k {print $2; exit}')
    emit "sshd:$keyword" "${value:-not set}" "setting" "source=sshd -T (the effective configuration)"
  done
elif [ -r "$etc/ssh/sshd_config" ]; then
  parsed=$(sshd_files "$etc/ssh/sshd_config")
  unread=$(printf '%s\n' "$parsed" | sed -n 's/^!unread //p' | tr '\n' ' ' | sed 's/ $//')
  for keyword in PermitRootLogin PasswordAuthentication; do
    value=$(printf '%s\n' "$parsed" | awk -v k="$(printf '%s' "$keyword" | tr 'A-Z' 'a-z')" '$1 == k {print $2; exit}')
    emit "sshd:$keyword" "${value:-not set}" "setting" \
      "source=$etc/ssh/sshd_config and its includes (read as $me; sshd -T needs root)$([ -n "$value" ] || printf ': not set there - the default of the build applies')${unread:+; not read: $unread}"
  done
  [ -z "$unread" ] || emit "sshd" "unreadable" "unreadable" "not readable as $me: $unread - what it says may stand before the values shown"
elif [ -e "$etc/ssh/sshd_config" ]; then
  emit "sshd" "unreadable" "unreadable" "$etc/ssh/sshd_config is not readable as $me, and sudo without a password is not allowed"
else
  emit "sshd" "unreadable" "unreadable" "no $etc/ssh/sshd_config on this host (no OpenSSH server found)"
fi

# --- the keys that open each account -----------------------------------------------------------------
if [ "$can_root" = yes ]; then
  told=" "
  while IFS=: read -r name _ uid _ _ home _; do
    { [ -n "$name" ] && [ -n "$home" ]; } || continue
    files=""
    [ -n "$effective" ] && files=$(as_root "$sshd_bin" -T -C "user=$name,host=localhost,addr=127.0.0.1" </dev/null | awk '$1 == "authorizedkeysfile" { sub(/^[^ ]+ /, ""); print; exit }')
    for file in ${files:-.ssh/authorized_keys .ssh/authorized_keys2}; do
      [ "$file" != none ] || continue
      file=$(printf '%s' "$file" | awk -v h="$home" -v u="$name" -v i="$uid" '{ out = ""; while ((n = index($0, "%")) > 0) { c = substr($0, n + 1, 1); out = out substr($0, 1, n - 1) (c == "h" ? h : c == "u" ? u : c == "U" ? i : c == "%" ? "%" : "%" c); $0 = substr($0, n + 2) } print out $0 }')
      case "$file" in /*) ;; *) file="$home/$file" ;; esac
      as_root test -f "$file" || continue
      while IFS= read -r line || [ -n "$line" ]; do
        line=$(printf '%s' "$line" | sed 's/^[[:space:]]*//; s/\r$//')
        case "$line" in ''|'#'*) continue ;; esac
        print=$(printf '%s\n' "$line" | ssh-keygen -l -f /dev/stdin 2>/dev/null | head -n 1)
        if [ -n "$print" ]; then
          fingerprint=$(printf '%s' "$print" | awk '{print $2}')
          kind=$(printf '%s' "$print" | awk '{print $NF}' | tr -d '()')
          comment=$(printf '%s' "$print" | awk '{$1=""; $2=""; $NF=""; print}' | sed 's/^ *//; s/ *$//')
        else
          # No ssh-keygen (or a line it cannot read): the line's own hash still names the key.
          fingerprint="sha256-of-line:$(printf '%s' "$line" | sha256sum | cut -c-32)"; kind="unknown"; comment=""
        fi
        case "$told" in *" $name:$fingerprint "*) continue ;; esac
        told="$told$name:$fingerprint "
        limits=$(printf '%s\n' "$line" | sed -nE 's/^(.*[^ ]) +(ssh-|ecdsa-|sk-ssh-|sk-ecdsa-)[^ ]+ +AAAA.*$/\1/p')
        emit "key:$name:$fingerprint" "$kind${limits:+, limited}" "key" "account=$name, file=$file, comment=${comment:--}, limits=${limits:-none}"
      done <<EOT
$(as_root cat "$file")
EOT
    done
  done <<EOT
$passwd
EOT
else
  emit "key" "unreadable" "unreadable" "the keys that open each account $need"
fi

printf ']\n'
