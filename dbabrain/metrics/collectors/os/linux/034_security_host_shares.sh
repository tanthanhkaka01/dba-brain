#!/bin/bash
# SECURITY_HOST_SHARES (Linux): the folders this host shares over NFS and Samba, and whether anybody on the network may write to them.
#
#   share:nfs <path> <clients>   value: 'anyone writes' (rw to every host), 'anyone reads' (ro to every host), else 'named hosts write' / 'read'
#   share:samba <name>           value: 'anyone writes' / 'anyone reads' (guests let in), else 'named accounts only'
#
# NFS believes the client about who is asking, so a client that may write may write as anybody the export does not squash: no_root_squash is in
# the message. /var/lib/nfs/etab is what is exported now; without it /etc/exports and exports.d, what was meant to be. Samba is read with testparm,
# else not. Always LOGGING: an inventory, whose comparison is SECURITY_HOST_SHARES_CHANGE. EXPORTS and SMB_CONF stand for the files in the tests.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"LOGGING","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$(json_escape "$4")"
}
me=$(id -un 2>/dev/null || echo unknown)
as_root=no
if [ "$(id -u)" -eq 0 ]; then as_root=yes; run() { "$@"; }
elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then as_root=yes; run() { sudo -n "$@"; }
else run() { "$@"; }
fi
count=0; open=0
printf '['
if [ -n "${EXPORTS+set}" ]; then table=$EXPORTS; from=given
elif [ -r /var/lib/nfs/etab ]; then table=$(cat /var/lib/nfs/etab 2>/dev/null); from=/var/lib/nfs/etab
else table=$(cat /etc/exports /etc/exports.d/*.exports 2>/dev/null); from=/etc/exports
fi
# "/path host(options) host(options)", a comment, a path in quotes; no client at all is every host.
while IFS='	' read -r path client options; do
  [ -n "$path" ] || continue
  case ",$options," in *,rw,*) may=write ;; *) may=read ;; esac
  case "$client" in ''|'*'|'0.0.0.0/0'|'::/0') who=anyone ;; *) who=named ;; esac
  if [ "$who" = anyone ]; then [ "$may" = write ] && { value="anyone writes"; open=$((open + 1)); } || value="anyone reads"
  else value="named hosts $may"; fi
  count=$((count + 1))
  mode=$(stat -c '%A %U:%G' "$path" 2>/dev/null)
  squash=$(case ",$options," in *,no_root_squash,*) echo 'root of the client is root here' ;; *,all_squash,*) echo 'every client is nobody here' ;; *) echo 'root of the client is nobody here' ;; esac)
  emit "share:nfs $path ${client:-*}" "$value" "share" "kind=NFS | share=$path | path=$path | through_the_share=${client:-*} $may; $squash | anyone_in_the_folder=${mode:-not read}"
done <<EOF
$(printf '%s\n' "$table" | sed 's/#.*//' | awk '
  NF { line = $0; sub(/^[ \t]+/, "", line)
    if (substr(line, 1, 1) == "\"") { line = substr(line, 2); n = index(line, "\""); path = substr(line, 1, n - 1); line = substr(line, n + 1) }
    else { n = match(line, /[ \t]/); path = n ? substr(line, 1, n - 1) : line; line = n ? substr(line, n) : "" }
    n = split(line, each, /[ \t]+/); told = 0
    for (i = 1; i <= n; i++) { if (each[i] == "") continue; told = 1; at = index(each[i], "("); client = at ? substr(each[i], 1, at - 1) : each[i]
      options = at ? substr(each[i], at + 1) : ""; sub(/\)$/, "", options); printf "%s\t%s\t%s\n", path, (client == "" ? "*" : client), (options == "" ? "ro" : options) }
    if (!told) printf "%s\t*\tro\n", path }')
EOF

if [ -n "${SMB_CONF+set}" ] || command -v testparm >/dev/null 2>&1; then
  if [ -n "${SMB_CONF+set}" ]; then conf=$SMB_CONF; else conf=$(testparm -s 2>/dev/null); fi
  while IFS='	' read -r name path guest write; do
    [ -n "$name" ] || continue
    if [ "$guest" = yes ]; then [ "$write" = yes ] && { value="anyone writes"; open=$((open + 1)); } || value="anyone reads"
    else value="named accounts only"; fi
    count=$((count + 1))
    emit "share:samba $name" "$value" "share" "kind=Samba | share=$name | path=$path | through_the_share=guests $guest, writing $write | anyone_in_the_folder=$(stat -c '%A %U:%G' "$path" 2>/dev/null || echo 'not read')"
  done <<EOF
$(printf '%s\n' "$conf" | awk '
  function tell() { if (name != "" && name != "global" && name != "homes" && name != "printers" && name != "print$") printf "%s\t%s\t%s\t%s\n", name, path, guest, write }
  /^[ \t]*\[/ { tell(); name = $0; gsub(/^[ \t]*\[|\][ \t]*$/, "", name); path = ""; guest = "no"; write = "no"; next }
  { eq = index($0, "="); if (!eq) next; k = tolower(substr($0, 1, eq - 1)); v = substr($0, eq + 1); gsub(/^[ \t]+|[ \t]+$/, "", k); gsub(/^[ \t]+|[ \t]+$/, "", v); y = (tolower(v) ~ /^(yes|true|1)$/) ? "yes" : "no"
    if (k == "path") path = v; if (k == "guest ok" || k == "public") guest = y; if (k == "read only") write = (y == "yes") ? "no" : "yes"; if (k == "writable" || k == "writeable" || k == "write ok") write = y }
  END { tell() }')
EOF
elif [ -e /etc/samba/smb.conf ]; then
  emit "share" "unreadable" "unreadable" "Samba is set up here and testparm is not: its shares are not read"
fi
emit "shares" "$count" "summary" "anyone_writes=$open | exports_read_from=$from | account=$me"
printf ']\n'
