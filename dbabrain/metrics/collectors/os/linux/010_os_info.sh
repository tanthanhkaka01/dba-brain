#!/bin/bash
# OS_INFO (Linux): the operating system, its name, its clock's zone, since when it runs, and what it runs on.
#
# machine   value: virtual, physical, or unknown where the firmware says nothing. In the message the hypervisor, the manufacturer and
#           the model, and - under Hyper-V, where its data exchange service (hv_kvp_daemon) runs in this machine - what the physical
#           host calls it and what that host is called. No other hypervisor tells a guest either: said in `names`, never guessed.
# DMI_DIR, KVP_FILE and DETECT_VIRT stand for the firmware's facts, Hyper-V's file and systemd's word in the tests; nothing sets them on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$4" "$(json_escape "$5")"
}

distro="unknown"
version=""
if [ -r /etc/os-release ]; then
  . /etc/os-release
  distro="${PRETTY_NAME:-$NAME}"
  version="${VERSION_ID:-}"
fi
kernel=$(uname -r)
arch=$(uname -m)
hostname=$(hostname -f 2>/dev/null || hostname)
timezone=$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || echo "unknown")
# When this boot began, by the journal: its first entry's time less how long the host had been up then. The wall clock less the up time is not that:
# it moves with the clock - 76 s further off a day on a host whose clock is set back daily - and /proc/uptime runs fast while the clock is slewed.
first_entry=$(${OS_JOURNALCTL:-journalctl} -b 0 -o json -q --no-pager 2>/dev/null | head -n 1)
wall=$(printf '%s' "$first_entry" | sed -n 's/.*"__REALTIME_TIMESTAMP" *: *"\([0-9]*\)[0-9]\{6\}".*/\1/p')
up=$(printf '%s' "$first_entry" | sed -n 's/.*"__MONOTONIC_TIMESTAMP" *: *"\([0-9]*\)".*/\1/p')
now=${OS_NOW_EPOCH:-$(date +%s)}
if [ -n "$wall" ] && [ -n "$up" ]; then boot_epoch=$(( wall - up / 1000000 )); uptime_seconds=$(( now - boot_epoch ))
else uptime_seconds=$(awk '{printf "%d", $1}' /proc/uptime 2>/dev/null || echo 0); boot_epoch=$(( now - uptime_seconds )); fi
last_boot=$(date -u -d "@$boot_epoch" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo "unknown")

# --- the machine: what its firmware calls itself, and else what systemd reads of the processor ---------------------------------
plain() { tr -d '\000-\037' 2>/dev/null | tr ',' ' ' | tr -s ' ' | sed 's/^ //; s/ $//'; }
dmi=${DMI_DIR:-/sys/class/dmi/id}
maker=$(cat "$dmi/sys_vendor" 2>/dev/null | plain); model=$(cat "$dmi/product_name" 2>/dev/null | plain)
seen=${DETECT_VIRT-$(systemd-detect-virt --vm 2>/dev/null)}
hypervisor=""
case "$maker $model" in
  *Microsoft*"Virtual Machine"*) hypervisor="Hyper-V" ;;
  *VMware*) hypervisor="VMware" ;;
  *VirtualBox*|*innotek*) hypervisor="VirtualBox" ;;
  *QEMU*|*KVM*|*"Standard PC"*|*oVirt*|*OpenStack*|*Nutanix*) hypervisor="KVM" ;;
  *Xen*|*"HVM domU"*) hypervisor="Xen" ;;
  *"Google Compute Engine"*) hypervisor="Google Compute Engine" ;;
esac
[ -z "$hypervisor" ] && [ -n "$seen" ] && [ "$seen" != none ] && hypervisor=$seen
if [ -n "$hypervisor" ]; then machine=virtual
elif [ -n "$maker$model" ] || [ "$seen" = none ]; then machine=physical
else machine=unknown
fi
facts="kind=$machine${hypervisor:+, hypervisor=$hypervisor}, manufacturer=${maker:-not read}, model=${model:-not read}"
if [ "$machine" = virtual ]; then
  # Hyper-V's own answer to a guest: records of a name in 512 bytes and a value in 2048.
  kvp=${KVP_FILE:-/var/lib/hyperv/.kvp_pool_3}; [ -r "$kvp" ] || kvp=/var/opt/hyperv/.kvp_pool_3
  told() { tr -s '\000' '\n' < "$kvp" 2>/dev/null | grep -A1 -x "$1" | sed -n 2p | plain; }
  if [ "$hypervisor" != "Hyper-V" ]; then facts="$facts, names=$hypervisor does not tell a machine its own name or its host"
  elif [ ! -r "$kvp" ]; then facts="$facts, names=Hyper-V's data exchange service (hv_kvp_daemon) does not run in this machine"
  else
    vm_name=$(told VirtualMachineName); vm_host=$(told PhysicalHostName)
    facts="$facts${vm_name:+, vm_name=$vm_name}${vm_host:+, vm_host=$vm_host}"
  fi
fi

printf '['
first=1
emit "os_name" "$distro" "text" "OK" "os_family=Linux, edition=$distro, version=$version, build=$kernel, architecture=$arch"
emit "hostname" "$hostname" "text" "OK" "hostname=$hostname"
emit "timezone" "$timezone" "text" "OK" "timezone=$timezone"
emit "last_boot_time" "$last_boot" "timestamp" "OK" "uptime_seconds=$uptime_seconds"
emit "machine" "$machine" "text" "OK" "$facts"
printf ']\n'
