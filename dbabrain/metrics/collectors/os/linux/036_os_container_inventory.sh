#!/bin/bash
# OS_CONTAINER_INVENTORY (Linux): the containers of this host, running or not, under Docker or Podman.
#
# Ten containers ran on a host whose page named none of them: its services say "docker", its ports say a container's name only where
# one is published, and DOCKER_CONTAINER_STATS reads the containers of the databases somebody registered.
#
#   container:<name>   value: its state (running, exited, restarting, paused, created, dead). In the message its image, its health
#                      where the image states a check, since when it runs, how often the engine started it again, what the engine does
#                      when it stops, its memory limit, the ports it publishes, and network=host where it shares the host's own.
#                      runs_as= the account its image or its start names, root where neither does; shares= what it shares with the host
#                      (network, processes); capabilities= what it was given beyond the usual. through= is what makes root in it root on the
#                      host: privileged, the engine's own socket, a folder of the host's system it may write to, or a capability that comes to
#                      the same; on_the_host=root then, or "not by its account" where it runs as somebody else. A folder inside the host's
#                      system counts where root runs or believes what is in it: a job in /etc/cron.d, a key in /root/.ssh, a program in
#                      /usr/local/bin. A disk of the host as a device is the same. guards_off= which of the kernel's guards (AppArmor,
#                      SELinux, seccomp) it was started without: not root by itself, one wall fewer
#   containers         how many run, and of how many
#
# Names and paths only: a container's environment holds passwords and is not asked for. Always LOGGING: an inventory. A container that is stopped may be meant to be. One "inspect" for all of them, changing nothing; sudo is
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

format='{{.Name}}|{{.Config.Image}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.State.StartedAt}}|{{.RestartCount}}|{{.HostConfig.RestartPolicy.Name}}|{{.HostConfig.Memory}}|{{.State.ExitCode}}|{{range $port, $bound := .NetworkSettings.Ports}}{{range $bound}}{{.HostPort}}->{{$port}} {{end}}{{end}}|{{.HostConfig.NetworkMode}}|{{.Config.User}}|{{.HostConfig.Privileged}}|{{.HostConfig.PidMode}}|{{range .HostConfig.CapAdd}}{{.}} {{end}}|{{range .Mounts}}{{.Source}}{{if not .RW}}:ro{{end}} {{end}}|{{range .HostConfig.Devices}}{{.PathOnHost}} {{end}}|{{range .HostConfig.SecurityOpt}}{{.}} {{end}}|{{.State.Pid}}'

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

# An engine that runs as an ordinary account, or gives root in a container another number, makes nobody root on the host.
apart=no; if [ -n "${ENGINE_OUTPUT+set}" ]; then secured=${ENGINE_SECURITY:-}; else secured=$(run "$engine" info --format '{{.SecurityOptions}}'); fi
case "$secured" in *rootless*|*userns*) apart=yes ;; esac
strong() { # an account whose home holds the keys of somebody who can be root: its name
  [ "$1" = root ] && return 0
  case " $(id -nG "$1" 2>/dev/null) " in *" sudo "*|*" wheel "*|*" admin "*|*" docker "*|*" root "*) return 0 ;; esac; return 1
}
as_root() { # privileged pid capabilities folders devices: what makes root in it root on the host, or nothing
  [ "$apart" = no ] || return 0
  why=""; also() { why="$why${why:+; }$1"; }
  [ "$1" = true ] && also "privileged"
  for right in $3; do case "${right#CAP_}" in
    ALL|SYS_ADMIN|SYS_MODULE|SYS_RAWIO|DAC_READ_SEARCH) also "the capability ${right#CAP_}" ;;
    SYS_PTRACE) [ "$2" = host ] && also "the capability SYS_PTRACE over the host's processes" ;; esac; done
  for folder in $4; do case "$folder" in                                    # of a socket, read-only is no less
    */docker.sock|*/podman.sock|*/containerd.sock|*/crio.sock|*/docker.sock:ro|*/podman.sock:ro|*/containerd.sock:ro|*/crio.sock:ro) also "the engine's socket" ;;
    *:ro) ;;
    /|/etc|/root|/root/*|/boot|/boot/*|/usr|/var|/run|/var/run|/var/lib|/var/lib/docker|/var/lib/docker/volumes|/var/lib/containerd|/proc|/sys|/dev|/home) also "the host's folder $folder" ;;
    /bin|/bin/*|/sbin|/sbin/*|/lib|/lib/*|/lib64|/lib64/*|/usr/bin|/usr/bin/*|/usr/sbin|/usr/sbin/*|/usr/lib|/usr/lib/*|/usr/lib64|/usr/libexec|/usr/libexec/*) also "the host's folder $folder" ;;
    /usr/local|/usr/local/bin|/usr/local/bin/*|/usr/local/sbin|/usr/local/sbin/*|/usr/local/lib|/usr/local/lib/*|/var/spool/cron|/var/spool/cron/*|/run/systemd|/run/systemd/*) also "the host's folder $folder" ;;
    /etc/cron*|/etc/anacrontab|/etc/systemd|/etc/systemd/*|/etc/init.d|/etc/init.d/*|/etc/rc*|/etc/sudoers*|/etc/pam*|/etc/security|/etc/security/*|/etc/ssh|/etc/ssh/*) also "the host's folder $folder" ;;
    /etc/passwd|/etc/shadow|/etc/group|/etc/gshadow|/etc/ld.so*|/etc/profile*|/etc/bash*|/etc/environment*|/etc/udev|/etc/udev/*|/etc/modprobe.d|/etc/modprobe.d/*|/etc/modules*|/etc/docker|/etc/docker/*|/etc/containerd|/etc/apt|/etc/apt/*|/etc/yum*|/etc/update-motd.d) also "the host's folder $folder" ;;
    /home/*) whose=${folder#/home/}; case "$whose" in */.ssh|*/.ssh/*) whose=${whose%%/*} ;; */*) continue ;; esac
      strong "$whose" && also "the home of $whose (who can be root)" ;; esac; done
  for device in $5; do case "$device" in
    /dev/sd*|/dev/nvme*|/dev/vd*|/dev/xvd*|/dev/hd*|/dev/dm-*|/dev/mapper/*|/dev/md*|/dev/mem|/dev/kmem|/dev/port) also "the host's device $device" ;; esac; done
  printf '%s' "$why"
}

all=0; running=0
while IFS='|' read -r name image state health started restarts policy memory code ports network user privileged pid rights folders devices guards process; do
  [ -n "$name" ] || continue
  name=${name#/}; all=$((all + 1))
  [ "$state" = running ] && running=$((running + 1))
  case "$memory" in ''|0|*[!0-9]*) limit=none ;; *) limit=$((memory / 1048576)) ;; esac
  case "$started" in 0001-*|'') started="never" ;; *) started=$(printf '%s' "$started" | sed -E 's/^([0-9-]+)[T ]([0-9:]+).*$/\1T\2Z/') ;; esac
  ports=$(printf '%s\n' $ports | sort -u | tr '\n' ' ' | sed 's/ $//')     # once, not once for IPv4 and once for IPv6
  through=$(as_root "$privileged" "$pid" "$rights" "$folders" "$devices"); on_the_host=""
  off=""; for guard in $guards; do case "$guard" in
    apparmor=unconfined|apparmor:unconfined) off="$off${off:+ }AppArmor" ;; seccomp=unconfined|seccomp:unconfined) off="$off${off:+ }seccomp" ;;
    label=disable|label:disable) off="$off${off:+ }SELinux" ;; esac; done
  # The account its image names, and who its first process is: an image of root whose entry point gives it up (postgres, mssql) reads as root.
  is=""; case "$process" in ''|0|*[!0-9]*) ;; *) is=$(stat -c %u "/proc/$process" 2>/dev/null) ;; esac
  account=${user:-root}; [ -n "$is" ] && [ "$is" != 0 ] && case "$account" in root|root:*|0|0:*) account="uid $is (its image: root)"; user="$is" ;; esac
  if [ -n "$through" ]; then case "$user" in ''|0|0:*|root|root:*) on_the_host=root ;; *) on_the_host="not by its account" ;; esac; fi
  shares=""; [ "$network" = host ] && shares=network; [ "$pid" = host ] && shares="$shares${shares:+ }processes"
  rights=$(printf '%s' "$rights" | sed 's/CAP_//g; s/ *$//')
  emit "container:$name" "$state" "container" \
    "name=$name, image=$image, health=${health:-none stated}, started=$started, restarts=${restarts:-0}, when_it_stops=${policy:-no}, memory_limit_mb=$limit$([ "$state" = running ] || printf ', exit_code=%s' "$code")${ports:+, ports=$ports}$([ "$network" = host ] && printf ', network=host'), runs_as=$account${shares:+, shares=$shares}${rights:+, capabilities=$rights}${off:+, guards_off=$off}${through:+, on_the_host=$on_the_host, through=$through}"
done <<EOT
$listed
EOT
emit 'containers' "$running" "summary" "running=$running, of=$all, engine=$engine, account=$me"
printf ']\n'
