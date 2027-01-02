#!/bin/bash
# SECURITY_HOST_AUTOSTART (Linux): what starts by itself on this host, as whom, and who could put another program in its place.
#
#   unit:<name>             an enabled systemd service, by the program of its ExecStart
#   timer:<name>            an enabled timer, by the program of the service it starts
#   cron:<file>:<program>   a line of /etc/crontab, of a file of /etc/cron.d or of an account's crontab; cron:<folder>/<file> a script of
#                           /etc/cron.hourly, .daily, .weekly, .monthly
#   boot:<what>             /etc/rc.local, and each library /etc/ld.so.preload puts into every program
#   <section>:(root's own places)   the entries whose program and file lie where only root's packages write, in one row: how many, and their names
#   sections, autostart     what was read, and how many
#
# The same question as on Windows (os/windows/040): a program that starts by itself is how something stays on a host after a restart. Each
# entry outside root's own places (/usr but /usr/local, /bin, /sbin, /lib, the cron folders) is a row whose value is its program, so
# SECURITY_HOST_AUTOSTART_CHANGE tells a new one, a missing one and one whose program is another; the others are one row a section, whose
# value is another when one of them is. Where a program only carries another (a shell, an interpreter, env, nice, sudo, run-parts ...) the
# files its line names are looked at too. Nothing else of a line is kept: it can hold a password.
#
# Graded - WARNING: an entry that runs as root whose program, the folder it lies in, or the file that names it (the unit, the crontab) can be
# written by an account that is not root: whoever that is runs as root at the next start. Every other row is LOGGING. The crontabs of accounts
# take root; without it the section says so. In the tests UNITS stands for the answer of systemctl show, ROOT for /, OWNERS for a file that
# says who owns what ("path owner group mode"). Nothing is changed on the host.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "${5:-LOGGING}" "$(json_escape "$4")"
}
clean() { printf '%s' "$1" | tr '|\t' '  '; }
ROOT=${ROOT:-}
me=$(id -un 2>/dev/null || echo unknown)
if [ "$(id -u)" -eq 0 ]; then as_root=yes; run() { "$@"; }
elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then as_root=yes; run() { sudo -n "$@"; }
else as_root=no; run() { "$@"; }
fi
facts() {
  # "owner group mode" of a path, through links; nothing where it is not there.
  if [ -n "${OWNERS:-}" ]; then
    awk -v p="$1" '$1 == p { print $2, $3, $4; hit = 1 } END { exit !hit }' "$OWNERS" && return
    [ -e "$ROOT$1" ] && echo "root root 755"
    return
  fi
  stat -L -c '%U %G %a' "$ROOT$1" 2>/dev/null
}
writers() {
  # Who, beside root, can put another file in this one's place: "the owner anna", "the group staff", "everybody"; nothing for root alone. In a
  # folder with the sticky bit (the crontabs', /tmp) a group or everybody may add a file and nobody replaces another's: that is no finding.
  local place user group mode found="" one folder sticky
  folder=$(dirname "$1")
  for place in "$1" "$folder"; do
    read -r user group mode <<<"$(facts "$place")"
    [ -n "$mode" ] || continue
    sticky=no
    if [ "$place" = "$folder" ] && [ "${#mode}" -eq 4 ] && [ $(( 10#${mode:0:1} & 1 )) -ne 0 ]; then sticky=yes; fi
    [ "$user" = root ] || { one="the owner $user"; case ", $found, " in *", $one, "*) ;; *) found="$found${found:+, }$one" ;; esac; }
    [ "$sticky" = no ] || continue
    if [ $(( 10#${mode: -2:1} & 2 )) -ne 0 ] && [ "$group" != root ]; then one="the group $group"; case ", $found, " in *", $one, "*) ;; *) found="$found${found:+, }$one" ;; esac; fi
    if [ $(( 10#${mode: -1} & 2 )) -ne 0 ]; then case ", $found, " in *", everybody, "*) ;; *) found="$found${found:+, }everybody" ;; esac; fi
  done
  printf '%s' "$found"
}
own_place() {
  # Where only root's packages write. A word without a folder is one of the shell itself.
  case "$1" in
    /usr/local/*) return 1 ;;
    /usr/*|/bin/*|/sbin/*|/lib/*|/lib64/*|/etc/cron.hourly/*|/etc/cron.daily/*|/etc/cron.weekly/*|/etc/cron.monthly/*|/etc/crontab|/etc/cron.d/*|/run/systemd/*) return 0 ;;
    /*) return 1 ;;
    *) return 0 ;;
  esac
}
resolve() {
  # A program as the system finds it: a bare name is looked for where cron and systemd look.
  local folder
  case "$1" in /*) printf '%s' "$1"; return ;; esac
  for folder in /usr/local/sbin /usr/local/bin /usr/sbin /usr/bin /sbin /bin; do
    if [ -f "$ROOT$folder/$1" ]; then printf '%s' "$folder/$1"; return; fi
  done
  printf '%s' "$1"
}
declare -A held counted seen
total=0; warned=0; listed=0; unread=""
entry() {
  # One thing that starts by itself: section, name, kind, program, account, when, the file that names it, the rest of its line (looked at,
  # not kept), and a file more that is judged with it (the service a timer starts).
  local section=$1 name=$2 kind=$3 as=${5:-root} when=$6 naming=$7 also=${9:-} full file word open="" who one there=yes inside=yes status=LOGGING detail shown named="" n=0 carries=no
  local -a words
  full=$(resolve "$4")
  case "$full" in /*) ;; *) carries=yes ;; esac
  case "$(basename "$full")" in sh|bash|dash|zsh|ksh|python|python[23]|python[23].*|perl|ruby|node|php|env|nice|ionice|flock|timeout|nohup|sudo|su|setsid|chrt|taskset|run-parts|xargs) carries=yes ;; esac
  if [ "$carries" = yes ]; then
    read -ra words <<<"$8"
    for word in "${words[@]}"; do
      word=${word#[\"\'\(\{]}; word=${word%[\"\'\)\}\;,]}; word=${word%[\"\'\)\}\;,]}
      case "$word" in /*) if [ -f "$ROOT$word" ] && [ "$word" != "$full" ]; then named="$named${named:+ }$word"; n=$((n + 1)); [ "$n" -ge 6 ] && break; fi ;; esac
    done
  fi
  for file in "$full" "$naming" $also $named; do
    [ -n "$file" ] || continue
    own_place "$file" || inside=no
    case "$file" in /*) ;; *) continue ;; esac
    if [ ! -e "$ROOT$file" ] && [ "$file" = "$full" ]; then there=no; fi
    who=$(writers "$file")
    while [ -n "$who" ]; do
      one=${who%%, *}; case "$who" in *", "*) who=${who#*, } ;; *) who="" ;; esac
      case ", $open, " in *", $one, "*) ;; *) open="$open${open:+, }$one" ;; esac
    done
  done
  if [ "$as" = root ] && [ -n "$open" ]; then status=WARNING; warned=$((warned + 1)); detail="its program, its folder or the file that names it can be written by $open: whoever that is runs as root at the next start"
  elif [ "$as" = root ]; then detail="only root can replace it"
  else detail="it runs as $as, not as root"; fi
  shown=$full; [ -n "$named" ] && shown="$full > ${named%% *}"
  total=$((total + 1))
  if [ "$inside" = yes ] && [ "$status" = LOGGING ]; then
    held[$section]="${held[$section]:-}$(clean "$name")=$shown
"
    counted[$section]=$(( ${counted[$section]:-0} + 1 ))
    return
  fi
  listed=$((listed + 1))
  emit "$section:$name" "$shown" "autostart" "kind=$kind | what=$(clean "$name") | program=$(clean "$shown") | named_by=$(clean "${naming:--}") | account=$(clean "$as") | starts=$when | for=$([ "$as" = root ] && echo 'the whole machine' || echo 'its own account') | is_there=$there | holder=$open | more_files=$(( n > 1 ? n - 1 : 0 )) | detail=$detail" "$status"
}
cron_file() {
  # The lines of one crontab: its path, whether it has a column for the account, and the account where it has none.
  local path=$1 column=$2 owner=$3 text line a b c d e user command program rest when name
  text=$(run cat "$ROOT$path" 2>/dev/null) || return 1
  while IFS= read -r line; do
    line=${line#"${line%%[![:space:]]*}"}
    case "$line" in ''|'#'*) continue ;; esac
    [[ "$line" =~ ^[A-Za-z_][A-Za-z0-9_]*[[:space:]]*= ]] && continue
    if [[ "$line" == @* ]]; then read -r a command <<<"$line"; [ "$a" = "@reboot" ] && when="with the system" || when="on a schedule"
    else read -r a b c d e command <<<"$line"; when="on a schedule"; fi
    if [ "$column" = yes ]; then read -r user command <<<"$command"; else user=$owner; fi
    read -r program rest <<<"$command"
    [ -n "$program" ] || continue
    name="$path:$(basename "$program")"
    if [ -n "${seen[$name]:-}" ]; then seen[$name]=$(( ${seen[$name]} + 1 )); name="$name#${seen[$name]}"; else seen[$name]=1; fi
    entry cron "$name" "cron line" "$program" "$user" "$when" "$path" "$rest"
  done <<<"$text"
  return 0
}
printf '['
# -- systemd: the enabled services and timers
if [ -n "${UNITS+set}" ]; then shown=$UNITS; systemd=yes; templates=0
elif command -v systemctl >/dev/null 2>&1; then
  systemd=yes
  all=$(systemctl list-unit-files --type=service --type=timer --state=enabled,enabled-runtime --no-legend --no-pager 2>/dev/null | awk '{print $1}')
  templates=$(printf '%s\n' "$all" | grep -c '@\.')
  names=$(printf '%s\n' "$all" | grep -v '@\.')
  shown=""
  if [ -n "$names" ]; then
    # shellcheck disable=SC2086
    shown=$(systemctl show --no-pager -p Id -p UnitFileState -p ExecStart -p User -p FragmentPath -p Unit $names 2>/dev/null)
    started=$(printf '%s\n' "$shown" | awk 'BEGIN { RS = ""; FS = "\n" } { id = ""; unit = ""; for (i = 1; i <= NF; i++) { if ($i ~ /^Id=/) id = substr($i, 4); else if ($i ~ /^Unit=/) unit = substr($i, 6) } if (id ~ /\.timer$/ && unit != "") print unit }' | sort -u)
    # shellcheck disable=SC2086
    [ -n "$started" ] && shown="$shown

$(systemctl show --no-pager -p Id -p UnitFileState -p ExecStart -p User -p FragmentPath $started 2>/dev/null)"
  fi
else systemd=no; shown=""; templates=0
fi
declare -A programs accounts files rests states starts
while IFS='|' read -r id state program user fragment unit rest; do
  [ -n "$id" ] || continue
  [ -n "${states[$id]:-}" ] && [[ "${states[$id]}" == enabled* ]] && continue
  states[$id]=$state; programs[$id]=$program; accounts[$id]=$user; files[$id]=$fragment; starts[$id]=$unit; rests[$id]=$rest
done <<EOF
$(printf '%s\n' "$shown" | awk 'BEGIN { RS = ""; FS = "\n" } {
  id = state = program = user = fragment = unit = rest = ""
  for (i = 1; i <= NF; i++) {
    if ($i ~ /^Id=/) id = substr($i, 4)
    else if ($i ~ /^UnitFileState=/) state = substr($i, 15)
    else if ($i ~ /^User=/) user = substr($i, 6)
    else if ($i ~ /^FragmentPath=/) fragment = substr($i, 14)
    else if ($i ~ /^Unit=/) unit = substr($i, 6)
    else if ($i ~ /^ExecStart=/ && program == "" && $i ~ /path=/) {
      program = $i; sub(/^.*path=/, "", program); sub(/ ;.*$/, "", program)
      rest = $i; if (rest ~ /argv\[\]=/) { sub(/^.*argv\[\]=/, "", rest); sub(/ ; ignore_errors=.*$/, "", rest); sub(/^[^ ]+ ?/, "", rest) } else rest = ""
    }
  }
  if (id != "") print id "|" state "|" program "|" user "|" fragment "|" unit "|" rest
}')
EOF
for id in $(printf '%s\n' "${!states[@]}" | sort); do
  [[ "${states[$id]}" == enabled* ]] || continue
  case "$id" in
    *.timer)
      to=${starts[$id]}
      entry timer "$id" "timer" "${programs[$to]:-nothing}" "${accounts[$to]:-root}" "on its timer" "${files[$id]}" "${rests[$to]:-}" "${files[$to]:-}" ;;
    *.service) entry unit "$id" "service" "${programs[$id]:-nothing}" "${accounts[$id]:-root}" "with the system" "${files[$id]}" "${rests[$id]}" ;;
  esac
done
# -- cron: the system's crontabs, each account's, and the scripts of the cron folders
cron_file /etc/crontab yes root
for file in "$ROOT"/etc/cron.d/*; do
  [ -f "$file" ] || continue
  case "$(basename "$file")" in .*|*.dpkg-*|*~) continue ;; esac
  cron_file "/etc/cron.d/$(basename "$file")" yes root
done
for folder in /var/spool/cron/crontabs /var/spool/cron; do
  [ -d "$ROOT$folder" ] || continue
  if ! of=$(run ls -1 "$ROOT$folder" 2>/dev/null); then
    unread="$unread${unread:+, }the crontabs of accounts"
    emit "cron" "unreadable" "unreadable" "the crontabs of accounts in $folder take root, and $me has no sudo without a password"
    continue
  fi
  for name in $of; do
    run test -f "$ROOT$folder/$name" 2>/dev/null || continue
    cron_file "$folder/$name" no "$name" || { unread="$unread${unread:+, }a crontab"; emit "cron" "unreadable" "unreadable" "the crontab of $name is closed to $me"; }
  done
done
for folder in /etc/cron.hourly /etc/cron.daily /etc/cron.weekly /etc/cron.monthly; do
  for file in "$ROOT$folder"/*; do
    [ -f "$file" ] || continue
    case "$(basename "$file")" in .*|*.dpkg-*|*~) continue ;; esac
    entry cron "$folder/$(basename "$file")" "cron script" "$folder/$(basename "$file")" root "on a schedule" "" ""
  done
done
# -- what the start itself runs, and what every program is made to load
for file in /etc/rc.local /etc/rc.d/rc.local; do
  if [ -x "$ROOT$file" ] && grep -qvE '^[[:space:]]*(#|$|exit 0)' "$ROOT$file" 2>/dev/null; then entry boot "$file" "start script" "$file" root "with the system" "" ""; fi
done
if [ -s "$ROOT/etc/ld.so.preload" ]; then
  for library in $(grep -vE '^[[:space:]]*#' "$ROOT/etc/ld.so.preload" 2>/dev/null); do
    entry boot "preload:$library" "library every program loads" "$library" root "with every program" "/etc/ld.so.preload" ""
  done
fi
for section in $(printf '%s\n' "${!held[@]}" | sort); do
  print=$(printf '%s' "${held[$section]}" | sort | { sha1sum 2>/dev/null || cksum; } | cut -c1-8)
  names=$(printf '%s' "${held[$section]}" | sort | sed 's/=.*$//' | paste -sd, - | sed 's/,/, /g' | cut -c1-3000)
  [ "${counted[$section]}" -eq 1 ] && many="1 entry" || many="${counted[$section]} entries"
  emit "$section:(root's own places)" "$many, $print" "autostart" "kind=$section | what=(root's own places) | program=$many where only root's packages write, told apart by $print | named_by=- | account= | starts=- | for=- | is_there=yes | holder= | more_files=0 | detail=one row for all of them; when one comes, goes or has another program the value is another | names=$names"
done
emit "sections" "unit|timer|cron|boot" "summary" "the sections this read is made of"
inside=0; for section in "${!counted[@]}"; do inside=$((inside + ${counted[$section]})); done
emit "autostart" "$total" "summary" "listed=$listed | in_roots_own_places=$inside | warnings=$warned | systemd=$systemd | unit_templates_not_listed=${templates:-0} | as_root=$as_root | not_read=${unread:-nothing} | account=$me"
printf ']\n'
