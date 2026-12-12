#!/bin/bash
# OS_SERVICE_INVENTORY (Linux): every running systemd service, with its CPU and memory, and one
# 'services' row counting the rest. Kept for watching (LOGGING), never an alert: OS_SERVICE_STATUS is
# the one that grades the services an operator named.
#
# The figures are the unit's, not its main process's: systemd's MemoryCurrent and CPUUsageNSec cover
# every process in the unit's cgroup, so a service that forks workers (php-fpm, postgres) reads as a
# whole. Where accounting is off ("[not set]") the main process stands in - its RSS, and the CPU time
# /proc/<pid>/stat shows over the same second - and the message says which source was read.
# CPU% is the delta over one second divided by the online CPUs: the 0-100 scale of the Windows variant.
# A host without systemd answers one LOGGING row saying so, rather than guessing from ps.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"LOGGING","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$3" "$(json_escape "$4")"
}

first=1
printf '['
if ! command -v systemctl >/dev/null 2>&1; then
  row services 0 services "systemd is not on this host: its services are not listed."
  printf ']\n'
  exit 0
fi

cpus=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)
[ "$cpus" -ge 1 ] 2>/dev/null || cpus=1
ticks=$(getconf CLK_TCK 2>/dev/null || echo 100)
units=$(systemctl list-units --type=service --state=running --no-legend --no-pager --plain 2>/dev/null | awk '{print $1}')

# One `systemctl show` per sample for all units: "Key=value" lines, a blank line between units.
sample() {
  # shellcheck disable=SC2086 - one argument per unit
  [ -n "$units" ] && systemctl show -p Id -p MainPID -p MemoryCurrent -p CPUUsageNSec -p Description $units 2>/dev/null |
    awk -F= -v ticks="$ticks" '
      function nz(v) { return v == "" ? "-" : v }
      /^Id=/ { id = substr($0, 4) }
      /^MainPID=/ { pid[id] = $2 }
      /^MemoryCurrent=/ { mem[id] = $2 }
      /^CPUUsageNSec=/ { cpu[id] = $2 }
      /^Description=/ { desc[id] = substr($0, 13) }
      END {
        for (u in pid) {
          proc = ""
          if (pid[u] > 0 && (getline line < ("/proc/" pid[u] "/stat")) > 0) {
            sub(/^.*\) /, "", line); split(line, f, " ")
            proc = (f[12] + f[13]) * 1000000000 / ticks
          }
          close("/proc/" pid[u] "/stat")
          # "-" for an empty field: a tab is whitespace to `read`, so two tabs in a row would be one
          # and every field after an empty one would shift left.
          printf "%s\t%s\t%s\t%s\t%s\t%s\n", u, nz(pid[u]), nz(mem[u]), nz(cpu[u]), nz(proc), nz(desc[u])
        }
      }'
}

start_ns=$(date +%s%N)
first_sample=$(sample)
sleep 1
second_sample=$(sample)
end_ns=$(date +%s%N)
elapsed_ns=$((end_ns - start_ns))
[ "$elapsed_ns" -gt 0 ] 2>/dev/null || elapsed_ns=1000000000

count=0
while IFS=$'\t' read -r unit pid mem cpu_ns proc_ns desc; do
  [ -n "$unit" ] || continue
  count=$((count + 1))
  before=$(printf '%s\n' "$first_sample" | awk -F'\t' -v u="$unit" '$1 == u { print $4 "\t" $5 }')
  cpu_before=${before%%$'\t'*}
  proc_before=${before#*$'\t'}
  source="unit"
  case "$mem" in ''|*[!0-9]*)
    source="main process"
    rss_kb=$(ps -o rss= -p "$pid" 2>/dev/null | tr -d ' ')
    mem=$(( ${rss_kb:-0} * 1024 )) ;;
  esac
  if [[ "$cpu_ns" =~ ^[0-9]+$ && "$cpu_before" =~ ^[0-9]+$ ]]; then
    used=$((cpu_ns - cpu_before))
  elif [[ "$proc_ns" =~ ^[0-9]+$ && "$proc_before" =~ ^[0-9]+$ ]]; then
    used=$((proc_ns - proc_before)); source="main process"
  else
    used=""
  fi
  memory_mb=$(awk -v b="$mem" 'BEGIN { printf "%.2f", b / 1048576 }')
  if [ -n "$used" ]; then
    cpu_percent=$(awk -v u="$used" -v e="$elapsed_ns" -v c="$cpus" 'BEGIN { if (u < 0) u = 0; printf "%.2f", u * 100 / e / c }')
  else
    cpu_percent="n/a"
  fi
  row "$unit" "$memory_mb" MB "description=$desc, state=running, pid=$pid, cpu_percent=$cpu_percent, memory_mb=$memory_mb, read_from=$source, logical_cpus=$cpus"
done < <(printf '%s\n' "$second_sample" | sort)

total=$(systemctl list-units --type=service --all --no-legend --no-pager --plain 2>/dev/null | wc -l)
failed=$(systemctl list-units --type=service --state=failed --no-legend --no-pager --plain 2>/dev/null | awk '{print $1}')
failed_count=$(printf '%s' "$failed" | grep -c . )
named=$(printf '%s\n' "$failed" | head -n 20 | paste -sd, - | sed 's/,/, /g')
[ "$failed_count" -gt 20 ] && named="$named, ... ($((failed_count - 20)) more)"
summary="running=$count, not_running=$((total - count)), total=$total, failed=$failed_count"
[ -n "$named" ] && summary="$summary: $named"
row services "$count" services "$summary"
printf ']\n'
