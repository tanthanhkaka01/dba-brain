#!/bin/bash
# OS_CLOCK (2.1.0, 1.505): the host's own clock, read by the operating system - beside INSTANCE_CLOCK,
# which reads it through the database (the operator, 2026-12-09: *the time is read both ways, by SQL and
# by the OS*). One row in the clock contract: server_utc, utc_offset_minutes, time_zone. The metrics app
# times this script around its whole run and grades it against the reference NTP servers.
now=$(date -u '+%Y-%m-%d %H:%M:%S.%N' 2>/dev/null)
case "$now" in
  *.[0-9]*) now="${now:0:26}" ;;          # microseconds: the form the SQL readings give
  *) now=$(date -u '+%Y-%m-%d %H:%M:%S') ;; # a date without %N (busybox)
esac
z=$(date '+%z')                            # +0700
sign=1; [ "${z:0:1}" = "-" ] && sign=-1
minutes=$(( sign * (10#${z:1:2} * 60 + 10#${z:3:2}) ))
name=""
if command -v timedatectl >/dev/null 2>&1; then name=$(timedatectl show -p Timezone --value 2>/dev/null); fi
[ -z "$name" ] && [ -r /etc/timezone ] && name=$(head -n 1 /etc/timezone)
[ -z "$name" ] && name=$(date '+%Z')
name=$(printf '%s' "$name" | tr -d '"\\')
printf '[{"server_utc":"%s","utc_offset_minutes":%s,"time_zone":"%s"}]\n' "$now" "$minutes" "$name"
