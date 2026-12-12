$ErrorActionPreference = 'Stop'
# OS_NETWORK_COUNTERS (Windows): each adapter's packet, error, discard and byte totals and its link
# speed - raw and ungraded (2.1.0).
#
# OS_NETWORK grades errors over a one-second sample once an hour. These are the totals the adapter
# keeps (Get-NetAdapterStatistics: 64-bit, so none wraps between two reads), read once with no wait, so
# OS_NETWORK_INTERVAL (a store metric, plan audits/20261211_plan_metrics_read_from_the_store.md)
# subtracts two collections and grades the whole interval: errors and drops as a share of the packets,
# utilisation of the link speed, and a speed lower than the last read's. Nothing here is graded: every
# row is LOGGING.
#
# One row per adapter that is up (as OS_NETWORK; InterfaceType 24, the loopback, left out), value rx + tx
# packets (unicast, multicast and broadcast), and in the message the rx_/tx_ packets, errors, dropped
# (discarded) and bytes totals, speed_mbps (the adapter's Speed; 0 is "unknown"), counters_since (the
# last boot) and counter_clock_s (the system's up time when read). An adapter disabled and enabled
# again starts from zero with the same boot: the store metric sees a total that went down.
# OS_NET_STATS / OS_PERF_SYSTEM name JSON files that stand for the adapters and the system in the
# tests; nothing sets them on a host.
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
function Read-Fixture($Variable) {
    $fixture = [Environment]::GetEnvironmentVariable($Variable)
    if ($fixture) { return @(Get-Content -Raw -Path $fixture | ConvertFrom-Json) }
    return $null
}
function Format-Number($Value) { ([decimal][math]::Floor([double]$Value)).ToString([Globalization.CultureInfo]::InvariantCulture) }
try {
    $adapters = Read-Fixture 'OS_NET_STATS'
    if ($null -eq $adapters) {
        $adapters = @()
        foreach ($adapter in @(Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.InterfaceType -ne 24 })) {
            $stat = Get-NetAdapterStatistics -Name $adapter.Name -ErrorAction SilentlyContinue
            if (-not $stat) { continue }
            $adapters += [pscustomobject]@{
                Name = $adapter.Name; Speed = $adapter.Speed; Status = $adapter.Status
                ReceivedUnicastPackets = $stat.ReceivedUnicastPackets; ReceivedMulticastPackets = $stat.ReceivedMulticastPackets
                ReceivedBroadcastPackets = $stat.ReceivedBroadcastPackets; SentUnicastPackets = $stat.SentUnicastPackets
                SentMulticastPackets = $stat.SentMulticastPackets; SentBroadcastPackets = $stat.SentBroadcastPackets
                ReceivedPacketErrors = $stat.ReceivedPacketErrors; OutboundPacketErrors = $stat.OutboundPacketErrors
                ReceivedDiscardedPackets = $stat.ReceivedDiscardedPackets; OutboundDiscardedPackets = $stat.OutboundDiscardedPackets
                ReceivedBytes = $stat.ReceivedBytes; SentBytes = $stat.SentBytes
            }
        }
    }
    $system = Read-Fixture 'OS_PERF_SYSTEM'
    if ($null -ne $system) {
        $since = [string]$system[0].since; $clock = [string]$system[0].uptime_s
    }
    else {
        $since = 'unknown'; $clock = 'unknown'
        try {
            $boot = (Get-CimInstance Win32_OperatingSystem -OperationTimeoutSec 10).LastBootUpTime
            $since = ([datetime]$boot).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        }
        catch { }
        try {
            $clock = Format-Number (Get-CimInstance Win32_PerfFormattedData_PerfOS_System -OperationTimeoutSec 10).SystemUpTime
        }
        catch { }
    }
    $rows = @()
    foreach ($a in ($adapters | Sort-Object Name)) {
        $rx = [double]$a.ReceivedUnicastPackets + [double]$a.ReceivedMulticastPackets + [double]$a.ReceivedBroadcastPackets
        $tx = [double]$a.SentUnicastPackets + [double]$a.SentMulticastPackets + [double]$a.SentBroadcastPackets
        $speed = if ([double]$a.Speed -gt 0) { Format-Number ([double]$a.Speed / 1000000) } else { 'unknown' }
        $rows += New-MetricRow $a.Name (Format-Number ($rx + $tx)) 'packets' 'LOGGING' (
            "interface=$($a.Name), link=$($a.Status), speed_mbps=$speed, rx_packets_total=$(Format-Number $rx), " +
            "tx_packets_total=$(Format-Number $tx), rx_errors_total=$(Format-Number $a.ReceivedPacketErrors), " +
            "tx_errors_total=$(Format-Number $a.OutboundPacketErrors), rx_dropped_total=$(Format-Number $a.ReceivedDiscardedPackets), " +
            "tx_dropped_total=$(Format-Number $a.OutboundDiscardedPackets), rx_bytes_total=$(Format-Number $a.ReceivedBytes), " +
            "tx_bytes_total=$(Format-Number $a.SentBytes), counters_since=$since, counter_clock_s=$clock, " +
            "source=Get-NetAdapterStatistics, note=cumulative_since_boot_subtract_two_collections")
    }
    if (-not $rows) { $rows = @(New-MetricRow 'network' '0' 'packets' 'LOGGING' 'No network adapter is up.') }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'network' 'UNKNOWN' 'packets' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
