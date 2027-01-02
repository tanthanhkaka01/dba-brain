#!/bin/bash
# SECURITY_HOST_CREDENTIALS (Linux): where on this host something lies with which one can sign in elsewhere, and who else may read it.
#
#   key:<file>          a private SSH key: 'no passphrase' opens whatever trusts it for whoever can read the file
#   file:<file>         a file that programs keep a password in: ~/.pgpass, ~/.my.cnf, ~/.netrc, ~/.git-credentials, ~/.docker/config.json with a login,
#                       the credentials files that /etc/fstab names for a share
#   fstab:<share>       a share whose password stands in /etc/fstab itself, which everybody may read
#   ticket:<file>       a Kerberos ticket in /tmp
#   container:<name>    a container that was given a password in its environment: whoever may use the engine reads it, and root (2.11). The names of the
#                       variables alone are asked for - the engine is told to print what stands before the "="; one that ends in _FILE names a file
#   file:<name>.env     a file of variables beside the compose file of a container, where one of them is a password
#   credentials         how many, and whether every home could be looked at
#
# Graded: WARNING where every account of this host may read it (the mode's last three, or /etc/fstab). Every other row is LOGGING. Only names, modes and
# whether a key asks for a passphrase: no key, password or ticket is ever printed. A login that is not root sees its own home alone, and that is said.
# HOMES, FSTAB and TICKETS stand for the places in the tests, CONTAINERS for what the engine answers, USERS_OF_THE_ENGINE for who may ask it.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$(json_escape "${5:-LOGGING}")" "$(json_escape "$4")"
}
if [ "$(id -u)" -eq 0 ]; then run() { "$@"; }; as_root=yes
elif [ -z "${HOMES+set}" ] && command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then run() { sudo -n "$@"; }; as_root=yes
else run() { "$@"; }; as_root=no; fi
count=0; open=0; closed=0
# tell <item> <value> <kind> <file> <detail>
tell() {
  mode=$(run stat -c '%a' "$4" 2>/dev/null); owner=$(run stat -c '%U' "$4" 2>/dev/null)
  case "$mode" in *[4567]) all=yes ;; *) all=no ;; esac
  status=LOGGING; detail=$5
  if [ "$all" = yes ]; then status=WARNING; open=$((open + 1)); detail="$detail; every account of this host may read it"; fi
  count=$((count + 1))
  emit "$1" "$2" "credential" "kind=$3 | what=$(printf '%s' "$4" | tr '|' ' ') | account=${owner:-not known} | kept=mode ${mode:-not read} | state=$2 | detail=$detail" "$status"
}
printf '['
homes=${HOMES-$(getent passwd 2>/dev/null | awk -F: '($3 == 0 || $3 >= 500) && $6 != "/" && $6 != "" { print $6 }' | sort -u)}
while IFS= read -r home; do
  [ -n "$home" ] && run test -d "$home" 2>/dev/null || continue
  if ! run ls -A "$home" >/dev/null 2>&1; then closed=$((closed + 1)); continue; fi
  while IFS= read -r file; do
    [ -n "$file" ] || continue
    head=$(run head -c 4096 "$file" 2>/dev/null | tr -d '\000')
    case "$head" in *"PRIVATE KEY-----"*) ;; *) continue ;; esac
    if [ -n "${KEYGEN+set}" ]; then empty=$KEYGEN
    elif command -v ssh-keygen >/dev/null 2>&1; then run ssh-keygen -y -P '' -f "$file" >/dev/null 2>&1 </dev/null && empty=yes || empty=no
    else empty=unknown; fi
    case "$empty" in yes) value="no passphrase" ;; no) value="has a passphrase" ;; *) value="passphrase not asked" ;; esac
    [ "$value" = "has a passphrase" ] && ! printf '%s' "$head" | grep -qE 'ENCRYPTED|OPENSSH PRIVATE KEY' && value="not readable by ssh"
    tell "key:$file" "$value" "private SSH key" "$file" "a key signs in wherever its public half was put"
  done <<EOF
$(run find "$home/.ssh" -maxdepth 1 -type f ! -name '*.pub' ! -name 'known_hosts*' ! -name 'authorized_keys*' ! -name config -size -64k 2>/dev/null | head -60)
EOF
  for name in .pgpass .my.cnf .netrc .git-credentials .docker/config.json; do
    file="$home/$name"
    run test -s "$file" 2>/dev/null || continue
    case "$name" in
      .docker/config.json) run grep -q '"auth"' "$file" 2>/dev/null || continue ;;
      .my.cnf) run grep -qiE '^[[:space:]]*password' "$file" 2>/dev/null || continue ;;
    esac
    tell "file:$file" "password in clear" "password file" "$file" "a program reads its password here"
  done
done <<EOF
$homes
EOF
fstab=${FSTAB-/etc/fstab}
if [ -r "$fstab" ]; then
  while IFS='	' read -r share options; do
    [ -n "$share" ] || continue
    case ",$options," in
      *,password=*|*,pass=*) count=$((count + 1)); open=$((open + 1))
        emit "fstab:$share" "password in clear" "credential" "kind=share | what=$share | account=root | kept=in $fstab itself | state=password in clear | detail=every account of this host may read $fstab" WARNING ;;
    esac
    named=$(printf '%s' ",$options" | sed -n 's/.*,cred\(entials\)\{0,1\}=\([^,]*\).*/\2/p')
    [ -n "$named" ] && run test -e "$named" 2>/dev/null && tell "file:$named" "password in clear" "share's password file" "$named" "for $share"
  done <<EOF
$(awk '!/^[ \t]*#/ && ($3 == "cifs" || $3 == "smb3" || $3 == "smbfs") { printf "%s\t%s\n", $1, $4 }' "$fstab" 2>/dev/null)
EOF
fi
while IFS= read -r file; do
  [ -n "$file" ] || continue
  tell "ticket:$file" "present" "Kerberos ticket" "$file" "it signs in as its owner until it ends"
done <<EOF
$(run find "${TICKETS-/tmp}" -maxdepth 1 -type f -name 'krb5cc_*' 2>/dev/null | head -60)
EOF
engine=""; for one in docker podman; do command -v "$one" >/dev/null 2>&1 && { engine=$one; break; }; done
names='{{.Name}}|{{index .Config.Labels "com.docker.compose.project.working_dir"}}|{{index .Config.Labels "com.docker.compose.project.environment_file"}}|{{range .Config.Env}}{{$said := split . "="}}{{if gt (len $said) 1}}{{if index $said 1}}{{index $said 0}} {{end}}{{end}}{{end}}'
if [ -n "${CONTAINERS+set}" ]; then held=$CONTAINERS
elif [ -n "$engine" ] && [ -z "${HOMES+set}" ]; then ids=$(run "$engine" ps -aq 2>/dev/null)
  # shellcheck disable=SC2086 - one id a word
  held=$( [ -n "$ids" ] && run "$engine" inspect --format "$names" $ids 2>/dev/null)
else held=""; fi
secret='(PASS(WORD|WD|PHRASE)?|_PWD|SECRET(_KEY)?|TOKEN|API_?KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIALS?)$'
if [ -n "$held" ]; then
  may=${USERS_OF_THE_ENGINE-$(getent group "$engine" 2>/dev/null | cut -d: -f4 | tr ',' ' ')}
  while IFS='|' read -r name folder stated variables; do
    [ -n "$name" ] || continue
    found=$(printf '%s\n' $variables | grep -E "$secret" | sort -u | tr '\n' ' ' | sed 's/ $//')
    [ -n "$found" ] || continue
    count=$((count + 1))
    emit "container:${name#/}" "password in clear" "credential" "kind=container's environment | what=${name#/}: $found | account=root${may:+ $may} | kept=in the container's own settings | state=password in clear | detail=who may use the engine reads it: docker inspect prints it"
  done <<EOF
$held
EOF
  while IFS= read -r file; do
    [ -n "$file" ] && run test -s "$file" 2>/dev/null || continue
    found=$(run sed -n 's/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}\([A-Za-z_][A-Za-z0-9_]*\)=..*/\2/p' "$file" 2>/dev/null | grep -iE "$secret" | sort -u | tr '\n' ' ' | sed 's/ $//')
    [ -n "$found" ] && tell "file:$file" "password in clear" "container's settings" "$file" "names $found"
  done <<EOF
$({ printf '%s\n' "$held" | cut -d'|' -f3 | tr ',' '\n'
  printf '%s\n' "$held" | cut -d'|' -f2 | sort -u | while IFS= read -r folder; do [ -n "$folder" ] && run find "$folder" -maxdepth 1 -type f -name '*.env' -size -64k 2>/dev/null; done; } | grep '^/' | sort -u | head -60)
EOF
fi
emit "credentials" "$count" "summary" "everybody_may_read=$open | homes_not_read=$closed | read_as_root=$as_root | account=$(id -un 2>/dev/null)"
printf ']\n'
