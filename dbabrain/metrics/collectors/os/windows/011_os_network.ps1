$ErrorActionPreference = 'Stop'
# OS_NETWORK (Windows): one row per adapter that is up (value: its IPv4 addresses) with send / receive
# Mbps rows, from Win32_PerfRawData_Tcpip_NetworkInterface read twice a second apart.
# Graded since 2.1.0 (audit 20261211 Windows (d) 6 and gap 9):
# - errors in the sample: received + outbound packet errors as % of the packets the sample moved,
#   WARNING at OS_NET_ERROR_WARN_PERCENT (1) once it moved OS_NET_MIN_PACKETS (100). The errors since
#   boot stay in the message, never graded: one error after boot held the adapter WARNING until the
#   next reboot.
# - a physical adapter that is enabled but disconnected while it holds a configured IPv4 address:
#   WARNING (SCOM: a disconnected adapter); disconnected with no address, or disabled: LOGGING.
# Reported, not graded: the since-boot totals
# (packets_total, errors_since_boot). The interval between two reads is OS_NETWORK_INTERVAL's, from
# OS_NETWORK_COUNTERS (a store metric, 2.1.0).
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
try {
    $rows = @()
    $errorWarn = Get-Setting 'OS_NET_ERROR_WARN_PERCENT' 1
    $minPackets = Get-Setting 'OS_NET_MIN_PACKETS' 100
    # BytesSentPersec/BytesReceivedPersec in the raw class are *cumulative counters*, not a rate,
    # despite the name. Two samples a second apart turn them into the throughput an operator
    # actually wants — a lifetime byte count says nothing about what the link is doing now.
    $before = @{}
    foreach ($stat in (Get-CimInstance Win32_PerfRawData_Tcpip_NetworkInterface)) {
        $before[$stat.Name] = $stat
    }
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    Start-Sleep -Seconds 1
    $watch.Stop()
    $seconds = [math]::Max($watch.Elapsed.TotalSeconds, 0.001)

    $stats = @{}
    foreach ($stat in (Get-CimInstance Win32_PerfRawData_Tcpip_NetworkInterface)) {
        $stats[$stat.Name] = $stat
    }
    # IPv4 address per interface index. Get-NetIPAddress is not reliable in every remote
    # runspace (it returned nothing on ORGAOS01, leaving the address empty), so the CIM
    # configuration class is the source and Get-NetIPAddress is only a fallback.
    $ipByIndex = @{}
    foreach ($config in (Get-CimInstance Win32_NetworkAdapterConfiguration | Where-Object { $_.IPEnabled })) {
        $ipv4 = @($config.IPAddress | Where-Object { $_ -match '^\d+\.\d+\.\d+\.\d+$' -and $_ -notlike '169.254.*' })
        if ($ipv4.Count -gt 0) { $ipByIndex[[int]$config.InterfaceIndex] = ($ipv4 -join ' ') }
    }
    # Every adapter that is up, not only -Physical ones: where NICs are teamed (ORGAOS01) the
    # IP lives on the team adapter while the traffic counters live on its physical members, so
    # filtering to physical adapters reports the host as having no IP address at all.
    foreach ($adapter in (Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.InterfaceType -ne 24 })) {
        $name = $adapter.Name
        $addresses = ''
        if ($ipByIndex.ContainsKey([int]$adapter.ifIndex)) {
            $addresses = $ipByIndex[[int]$adapter.ifIndex]
        }
        if (-not $addresses) {
            $addresses = (Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
                Where-Object { $_.IPAddress -notlike '169.254.*' } | Select-Object -ExpandProperty IPAddress) -join ' '
        }
        if (-not $addresses) { $addresses = 'unknown' }
        $speedMbps = if ($adapter.LinkSpeed) { [math]::Round([double]$adapter.Speed / 1000000, 0) } else { 0 }
        # Perf counter instance names replace '#', '/' and '\' in the adapter description.
        $key = ($adapter.InterfaceDescription -replace '[#\\/]', '_')
        $stat = $stats[$key]
        $sent = if ($stat) { [int64]$stat.BytesSentPersec } else { 0 }
        $received = if ($stat) { [int64]$stat.BytesReceivedPersec } else { 0 }
        $errors = if ($stat) { [int64]($stat.PacketsOutboundErrors + $stat.PacketsReceivedErrors) } else { 0 }
        $discards = if ($stat) { [int64]($stat.PacketsOutboundDiscarded + $stat.PacketsReceivedDiscarded) } else { 0 }
        $old = $before[$key]
        $sampleErrors = 0; $samplePackets = 0
        if ($stat -and $old) {
            $sampleErrors = [math]::Max([double]($stat.PacketsOutboundErrors + $stat.PacketsReceivedErrors) -
                [double]($old.PacketsOutboundErrors + $old.PacketsReceivedErrors), 0)
            $samplePackets = [math]::Max([double]$stat.PacketsPersec - [double]$old.PacketsPersec, 0)
        }
        $errorPercent = if ($samplePackets -gt 0) { [math]::Round($sampleErrors * 100 / $samplePackets, 2) } else { 0 }
        $status = if ($samplePackets -ge $minPackets -and $errorPercent -ge $errorWarn) { 'WARNING' } else { 'OK' }
        $packetsTotal = if ($stat) { [double]$stat.PacketsPersec } else { 0 }
        $rows += New-MetricRow $name $addresses 'text' $status (
            "link=Up, speed_mbps=$speedMbps, bytes_sent=$sent, bytes_received=$received, errors=$errors, dropped=$discards, " +
            "errors_in_sample=$sampleErrors, packets_in_sample=$samplePackets, error_percent=$errorPercent, " +
            "error_warn_percent=$errorWarn, errors_since_boot=$errors, packets_total=$packetsTotal")

        # Throughput now, from the one-second delta of those cumulative counters. Its own rows,
        # so each is a chartable series (the row above carries an IP address as its value).
        if ($stat -and $old) {
            $sendMbps = [math]::Round(((([double]$stat.BytesSentPersec - [double]$old.BytesSentPersec) / $seconds) * 8) / 1000000, 2)
            $recvMbps = [math]::Round(((([double]$stat.BytesReceivedPersec - [double]$old.BytesReceivedPersec) / $seconds) * 8) / 1000000, 2)
            if ($sendMbps -lt 0) { $sendMbps = 0 }
            if ($recvMbps -lt 0) { $recvMbps = 0 }
            $rows += New-MetricRow "$name send" $sendMbps 'Mbps' 'OK' "$name is sending $sendMbps Mbps (link speed $speedMbps Mbps)."
            $rows += New-MetricRow "$name receive" $recvMbps 'Mbps' 'OK' "$name is receiving $recvMbps Mbps (link speed $speedMbps Mbps)."
        }
    }
    # A physical adapter that is not up: a lost link where it carries an address, else a spare port.
    foreach ($adapter in @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.Status -ne 'Up' })) {
        $addresses = ''
        if ($ipByIndex.ContainsKey([int]$adapter.ifIndex)) { $addresses = $ipByIndex[[int]$adapter.ifIndex] }
        if ($adapter.Status -eq 'Disconnected' -and $addresses) {
            $status = 'WARNING'; $why = "enabled and disconnected while it holds $addresses - the path it serves is gone"
        }
        elseif ($adapter.Status -eq 'Disconnected') { $status = 'LOGGING'; $why = 'disconnected, no address configured on it: a spare port' }
        else { $status = 'LOGGING'; $why = "$($adapter.Status) (switched off or not present)" }
        $rows += New-MetricRow $adapter.Name $addresses 'text' $status "link=$($adapter.Status): $why"
    }
    if (-not $rows) { $rows = @(New-MetricRow 'network' 'UNKNOWN' 'text' 'UNKNOWN' 'No network adapter is up.') }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'network' 'UNKNOWN' 'text' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
