#!/bin/bash
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
value="UNKNOWN"
status="UNKNOWN"
message="No supported time sync status command was found."
if command -v timedatectl >/dev/null 2>&1; then
  value=$(timedatectl show -p NTPSynchronized --value 2>/dev/null || true)
  if [ "$value" = "yes" ]; then status="OK"; elif [ "$value" = "no" ]; then status="WARNING"; else status="UNKNOWN"; fi
  message="timedatectl NTPSynchronized is ${value:-UNKNOWN}."
elif command -v chronyc >/dev/null 2>&1; then
  # chronyc answers while unsynchronised too: its Leap status says which (2.1.0, 1.505).
  leap=$(chronyc tracking 2>/dev/null | sed -n 's/^Leap status *: *//p')
  if [ -z "$leap" ]; then value="unsynchronized"; status="WARNING"; message="chronyc tracking failed."
  elif [ "$leap" = "Not synchronised" ]; then value="unsynchronized"; status="WARNING"; message="chronyc Leap status is Not synchronised."
  else value="synchronized"; status="OK"; message="chronyc Leap status is ${leap}."; fi
elif command -v ntpq >/dev/null 2>&1; then
  if ntpq -p >/dev/null 2>&1; then value="synchronized"; status="OK"; message="ntpq peers query succeeded."; else value="unsynchronized"; status="WARNING"; message="ntpq peers query failed."; fi
fi
printf '[{"metric_item":"time_sync","metric_value":"%s","metric_unit":"status","status":"%s","message":"%s"}]\n' \
  "$(json_escape "$value")" "$status" "$(json_escape "$message")"
