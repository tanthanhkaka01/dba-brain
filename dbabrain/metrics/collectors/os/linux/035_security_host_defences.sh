#!/bin/bash
# SECURITY_HOST_DEFENCES (Linux): what stands between this host and somebody who should not be on it, and whether it is on.
#
#   firewall:<tool>     ufw, firewalld, nftables, iptables: 'on' when it is in force. in_force=none on the row that says it of all of them: no
#                       tool is on and no rule is loaded. iptables alone does not say that - what firewalld and nftables load is in tables of
#                       their own, which it does not list - and a login that may not read the rules does not either.
#   confinement:<name>  SELinux 'enforcing' / 'permissive' / 'off'; AppArmor 'on' / 'off'
#   way_in:account lockout, way_in:password length   after how many wrong passwords an account is locked (pam_faillock, pam_tally2) and how long one has
#                       to be (pam_pwquality, else what pam_unix asks) - where a password lets somebody in at all (2.11)
#   watcher:<service>   auditd, fail2ban, and every other one of HOST_AV_SERVICES that is installed: 'running' / 'not running'
#
# metric_value is what a change is told of. Always LOGGING: a database host in an office is often without a firewall by decision, and Docker writes
# rules of its own beside it. Which rules are loaded takes root; without it a tool is told by its service and its own file, and the rules are not
# read. Nothing is changed on the host. PAM_DIR and SECURITY_DIR stand for /etc/pam.d and /etc/security in the tests.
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
said() { emit "$1" "$3" "defence" "kind=$2 | what=$4 | state=$3${6:+ | $6} | detail=$5"; }
printf '['
emit "sections" "firewall|firewall_rules|confinement|watcher|way_in" "summary" "what this read is made of"
policy=""; in_force="not read"
if [ "$as_root" = yes ]; then
  in_force=none
  policy=$(run iptables -S INPUT 2>/dev/null | awk '$1 == "-P" {p = $3} $1 == "-A" {n++} END {if (p != "") print p " " n + 0}')
  case "$policy" in ""|ACCEPT\ 0) ;; *) in_force=iptables ;; esac
  # Rules of nftables' own, as 032 counts them: a chain for what comes in, in a table that is none of iptables'.
  own=$(run nft list ruleset 2>/dev/null | awk '/^table/ {t = $2 " " $3} /hook input/ && t !~ /^ip6? (filter|nat|mangle|raw|security)$/ {n++} END {print n + 0}')
  [ "${own:-0}" -gt 0 ] && in_force=nftables
  grep -qiE '^ENABLED=yes' /etc/ufw/ufw.conf 2>/dev/null && in_force=ufw
  for tool in firewalld nftables; do installed "$tool" && active "$tool" && in_force=$tool; done
fi
nothing=""; [ "$in_force" = none ] && nothing="in_force=none"
# Said once: by the row of the rules, and by the tool's own only where there is no such row.
by_tool=""; [ -z "$policy" ] && by_tool=$nothing
found=no
if command -v ufw >/dev/null 2>&1 || [ -e /etc/ufw/ufw.conf ]; then
  found=yes
  if grep -qiE '^ENABLED=yes' /etc/ufw/ufw.conf 2>/dev/null; then said "firewall:ufw" firewall on "ufw" "switched on in /etc/ufw/ufw.conf; a port Docker publishes passes beside its rules"
  else said "firewall:ufw" firewall off "ufw" "installed and not switched on" "$by_tool"; fi
fi
if installed firewalld; then
  found=yes
  if active firewalld; then said "firewall:firewalld" firewall on "firewalld" "running"; else said "firewall:firewalld" firewall off "firewalld" "installed and not running" "$by_tool"; fi
fi
if installed nftables && active nftables; then found=yes; said "firewall:nftables" firewall on "nftables" "its service loaded /etc/nftables.conf"; fi
if [ "$as_root" = yes ]; then
  if [ -n "$policy" ]; then
    case "$policy" in ACCEPT\ 0) state=off ;; *) state=on ;; esac
    said "firewall:iptables" firewall "$state" "the rules loaded for what comes in" "policy ${policy% *}, ${policy#* } rule(s)" "$nothing"; found=yes
  fi
else emit "firewall_rules" "unreadable" "unreadable" "which rules are loaded takes root, and $me has no sudo without a password"
fi
[ "$found" = yes ] || said "firewall:none" firewall "none found" "none" "neither ufw, firewalld nor nftables is installed and running" "$nothing"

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
pam=${PAM_DIR:-/etc/pam.d}; security=${SECURITY_DIR:-/etc/security}
setting() { sed -n "s/^[[:space:]]*$2[[:space:]]*=[[:space:]]*\([0-9]\{1,\}\).*/\1/p" "$1" 2>/dev/null | tail -n 1; }
rule() { cat "$pam"/common-* "$pam"/system-auth "$pam"/password-auth 2>/dev/null | grep -vE '^[[:space:]]*#' | grep -E "$1" | head -n 1; }
if [ -d "$pam" ]; then
  line=$(rule 'pam_(faillock|tally2)\.so'); tries=""
  if [ -n "$line" ]; then
    tries=$(printf '%s' "$line" | sed -n 's/.*deny=\([0-9]*\).*/\1/p'); [ -n "$tries" ] || tries=$(setting "$security/faillock.conf" deny); tries=${tries:-3}
    lasts=$(printf '%s' "$line" | sed -n 's/.*unlock_time=\([0-9]*\).*/\1/p'); [ -n "$lasts" ] || lasts=$(setting "$security/faillock.conf" unlock_time); lasts=${lasts:-600}
  fi
  if [ "${tries:-0}" -gt 0 ]; then
    [ "$lasts" -gt 0 ] && how="locked for $((lasts / 60)) min" || how="locked until an administrator unlocks it"
    said "way_in:account lockout" "way in" "after $tries wrong passwords" "an account of this host, wrong passwords" "$how"
  else said "way_in:account lockout" "way in" "never locked" "an account of this host, wrong passwords" "neither pam_faillock nor pam_tally2 is in use: as many passwords can be tried as time allows, where one lets somebody in"; fi
  line=$(rule 'pam_(pwquality|cracklib)\.so'); length=""
  if [ -n "$line" ]; then
    length=$(printf '%s' "$line" | sed -n 's/.*minlen=\([0-9]*\).*/\1/p'); [ -n "$length" ] || length=$(setting "$security/pwquality.conf" minlen); length=${length:-8}
  else length=$(rule 'password.*pam_unix\.so' | sed -n 's/.*minlen=\([0-9]*\).*/\1/p'); length=${length:-6}; fi
  said "way_in:password length" "way in" "$length characters" "an account of this host, shortest password" "asked when a password is set"
fi
printf ']\n'
