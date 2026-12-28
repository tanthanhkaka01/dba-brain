#!/bin/bash
# OS_CONTAINER_INVENTORY (Linux): the containers of this host, running or not, under Docker or Podman.
#
# Ten containers ran on a host whose page named none of them: its services say "docker", its ports say a container's name only where
# one is published, and DOCKER_CONTAINER_STATS reads the containers of the databases somebody registered.
#
#   container:<name>   value: its state (running, exited, restarting, paused, created, dead). In the message its image, its health
#                      where the image states a check, since when it runs, how often the engine started it again, what the engine does
#                      when it stops, its memory limit, the ports it publishes, and network=host where it shares the host's own
#   containers         how many run, and of how many
#
# Always LOGGING: an inventory. A container that is stopped may be meant to be. One "inspect" for all of them, changing nothing; sudo is
# used where the login already has it without a password, never asked for. ENGINE_OUTPUT stands for the command in the tests; nothing
# sets it on a host.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"LOGGING","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$(json_escape "$4")"
}
me=$(id -un 2>/dev/null || echo unknown)
run() { "$@" 2>/dev/null || { [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1 && sudo -n "$@" 2>/dev/null; }; }

format='{{.Name}}|{{.Config.Image}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.State.StartedAt}}|{{.RestartCount}}|{{.HostConfig.RestartPolicy.Name}}|{{.HostConfig.Memory}}|{{.State.ExitCode}}|{{range $port, $bound := .NetworkSettings.Ports}}{{range $bound}}{{.HostPort}}->{{$port}} {{end}}{{end}}|{{.HostConfig.NetworkMode}}'

engine=""
for one in docker podman; do command -v "$one" >/dev/null 2>&1 && { engine=$one; break; }; done
[ -n "${ENGINE_OUTPUT+set}" ] && engine=docker
printf '['
if [ -z "$engine" ]; then
  emit 'containers' "0" "summary" "no docker and no podman on this host"
  printf ']\n'; exit 0
fi
if [ -n "${ENGINE_OUTPUT+set}" ]; then listed=$ENGINE_OUTPUT
elif ! ids=$(run "$engine" ps -aq); then
  emit "container" "unreadable" "unreadable" "$engine is on this host and does not answer $me"
  emit 'containers' "unknown" "summary" "engine=$engine, account=$me"
  printf ']\n'; exit 0
# A container that ends between the two commands is an error of inspect's about that one: the others are printed.
elif [ -n "$ids" ]; then listed=$("$engine" inspect --format "$format" $ids 2>/dev/null)
  # shellcheck disable=SC2086 - one id a word
  [ -n "$listed" ] || listed=$(sudo -n "$engine" inspect --format "$format" $ids 2>/dev/null)
else listed=""
fi

all=0; running=0
while IFS='|' read -r name image state health started restarts policy memory code ports network; do
  [ -n "$name" ] || continue
  name=${name#/}; all=$((all + 1))
  [ "$state" = running ] && running=$((running + 1))
  case "$memory" in ''|0|*[!0-9]*) limit=none ;; *) limit=$((memory / 1048576)) ;; esac
  case "$started" in 0001-*|'') started="never" ;; *) started=$(printf '%s' "$started" | sed -E 's/^([0-9-]+)[T ]([0-9:]+).*$/\1T\2Z/') ;; esac
  ports=$(printf '%s\n' $ports | sort -u | tr '\n' ' ' | sed 's/ $//')     # once, not once for IPv4 and once for IPv6
  emit "container:$name" "$state" "container" \
    "name=$name, image=$image, health=${health:-none stated}, started=$started, restarts=${restarts:-0}, when_it_stops=${policy:-no}, memory_limit_mb=$limit$([ "$state" = running ] || printf ', exit_code=%s' "$code")${ports:+, ports=$ports}$([ "$network" = host ] && printf ', network=host')"
done <<EOT
$listed
EOT
emit 'containers' "$running" "summary" "running=$running, of=$all, engine=$engine, account=$me"
printf ']\n'
