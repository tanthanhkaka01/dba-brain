#!/bin/bash
# SECURITY_HOST_DEFENCES (Linux): what stands between this host and somebody who should not be on it, and whether it is on.
#
#   firewall:<tool>     ufw, firewalld, nftables, iptables: 'on' when it is in force
#   confinement:<name>  SELinux 'enforcing' / 'permissive' / 'off'; AppArmor 'on' / 'off'
#   watcher:<service>   auditd, fail2ban, and every other one of HOST_AV_SERVICES that is installed: 'running' / 'not running'
#
# metric_value is what a change is told of. Always LOGGING: a database host in an office is often without a firewall by decision, and Docker writes
# rules of its own beside it. Which rules are loaded takes root; without it a tool is told by its service and its own file, and the rules are not
# read. Nothing is changed on the host.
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
active() { systemctl is-active --quiet "$1" 2>/dev/null; }
installed() { [ -n "$(systemctl list-unit-files --no-legend "$1.service" 2>/dev/null)" ]; }
said() { emit "$1" "$3" "defence" "kind=$2 | what=$4 | state=$3 | detail=$5"; }
printf '['
found=no
if command -v ufw >/dev/null 2>&1 || [ -e /etc/ufw/ufw.conf ]; then
  found=yes
  if grep -qiE '^ENABLED=yes' /etc/ufw/ufw.conf 2>/dev/null; then said "firewall:ufw" firewall on "ufw" "switched on in /etc/ufw/ufw.conf; a port Docker publishes passes beside its rules"
  else said "firewall:ufw" firewall off "ufw" "installed and not switched on"; fi
fi
if installed firewalld; then
  found=yes
  if active firewalld; then said "firewall:firewalld" firewall on "firewalld" "running"; else said "firewall:firewalld" firewall off "firewalld" "installed and not running"; fi
fi
if installed nftables && active nftables; then found=yes; said "firewall:nftables" firewall on "nftables" "its service loaded /etc/nftables.conf"; fi
if [ "$as_root" = yes ]; then
  policy=$(run iptables -S INPUT 2>/dev/null | awk '$1 == "-P" {p = $3} $1 == "-A" {n++} END {if (p != "") print p " " n + 0}')
  if [ -n "$policy" ]; then
    case "$policy" in ACCEPT\ 0) state=off ;; *) state=on ;; esac
    said "firewall:iptables" firewall "$state" "the rules loaded for what comes in" "policy ${policy% *}, ${policy#* } rule(s)"; found=yes
  fi
else emit "firewall_rules" "unreadable" "unreadable" "which rules are loaded takes root, and $me has no sudo without a password"
fi
[ "$found" = yes ] || said "firewall:none" firewall "none found" "none" "neither ufw, firewalld nor nftables is installed and running"

if [ -r /sys/fs/selinux/enforce ]; then
  [ "$(cat /sys/fs/selinux/enforce)" = 1 ] && state=enforcing || state=permissive
  said "confinement:SELinux" confinement "$state" "SELinux" "permissive: what it would have stopped is written down and let through"
elif [ -e /etc/selinux/config ]; then said "confinement:SELinux" confinement off "SELinux" "installed and switched off"
fi
if [ -r /sys/module/apparmor/parameters/enabled ]; then
  [ "$(cat /sys/module/apparmor/parameters/enabled)" = Y ] && state=on || state=off
  said "confinement:AppArmor" confinement "$state" "AppArmor" "in the kernel; which programs it holds is not read"
fi
for name in auditd fail2ban ${HOST_AV_SERVICES:-clamav-daemon falcon-sensor sentinelone ds_agent mdatp eea esets cbagentd elastic-agent wazuh-agent}; do
  installed "$name" || continue
  if active "$name"; then state=running; else state="not running"; fi
  said "watcher:$name" watcher "$state" "$name" "a service of this host"
done
printf ']\n'
