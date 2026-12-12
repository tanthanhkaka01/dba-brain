$ErrorActionPreference = 'Stop'
# OS_TCP_HEALTH (Windows): the network's errors as TCP sees them - the USE method's errors for the
# network, which OS_NETWORK's adapter state and throughput do not show. A database whose clients see
# timeouts on a healthy-looking host often shows them here first.
# - tcp_retransmit: segments retransmitted over segments sent, IPv4 and IPv6 together, over
#   OS_SAMPLE_SECONDS (2), from the raw Tcpip counters differenced; WARNING at
#   OS_TCP_RETRANS_WARN_PERCENT (5) once OS_TCP_MIN_SEGMENTS (200) were sent - a few lost segments on
#   an idle host are not a finding. The same names and limits as the Linux script.
# - tcp_connection_failures and tcp_resets in the sample, tcp_established now - not graded.
# OS_PERF_BEFORE / OS_PERF_AFTER name JSON files (an array: the v4 row and the v6 row) that stand for
# the two reads in the tests; nothing sets them on a host.
$PerfBudgetSeconds = 22
$scriptWatch = [System.Diagnostics.Stopwatch]::StartNew()
function Get-PerfTimeout {
    [uint32][math]::Max(1, [math]::Floor($PerfBudgetSeconds - $scriptWatch.Elapsed.TotalSeconds))
}
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
function Read-Tcp($FixtureVariable) {
    $fixture = [Environment]::GetEnvironmentVariable($FixtureVariable)
    if ($fixture) { return @(Get-Content -Raw -Path $fixture | ConvertFrom-Json) }
    $rows = @(Get-CimInstance Win32_PerfRawData_Tcpip_TCPv4 -OperationTimeoutSec (Get-PerfTimeout))
    try { $rows += @(Get-CimInstance Win32_PerfRawData_Tcpip_TCPv6 -OperationTimeoutSec (Get-PerfTimeout)) } catch { }
    return $rows
}
function Get-Sum($Rows, $Name) {
    $total = 0.0
    foreach ($row in $Rows) { $total += [double]$row.$Name }
    return $total
}
try {
    $sampleSeconds = Get-Setting 'OS_SAMPLE_SECONDS' 2
    $warn = Get-Setting 'OS_TCP_RETRANS_WARN_PERCENT' 5
    $minSegments = Get-Setting 'OS_TCP_MIN_SEGMENTS' 200
    $before = Read-Tcp 'OS_PERF_BEFORE'
    if (-not [Environment]::GetEnvironmentVariable('OS_PERF_AFTER')) { Start-Sleep -Seconds $sampleSeconds }
    $after = Read-Tcp 'OS_PERF_AFTER'

    $sent = [math]::Max((Get-Sum $after 'SegmentsSentPersec') - (Get-Sum $before 'SegmentsSentPersec'), 0)
    $resent = [math]::Max((Get-Sum $after 'SegmentsRetransmittedPersec') - (Get-Sum $before 'SegmentsRetransmittedPersec'), 0)
    $percent = if ($sent -gt 0) { [math]::Round($resent * 100 / $sent, 2) } else { 0 }
    $status = if ($sent -ge $minSegments -and $percent -ge $warn) { 'WARNING' } else { 'OK' }
    $rows = @(New-MetricRow 'tcp_retransmit' $percent 'percent' $status (
        "tcp_retransmit=$percent% ($resent of $sent segments sent in $($sampleSeconds)s, IPv4 + IPv6), " +
        "warn_at=$warn% from $minSegments segments"))
    $failures = [math]::Max((Get-Sum $after 'ConnectionFailures') - (Get-Sum $before 'ConnectionFailures'), 0)
    $resets = [math]::Max((Get-Sum $after 'ConnectionsReset') - (Get-Sum $before 'ConnectionsReset'), 0)
    $rows += New-MetricRow 'tcp_connection_failures' $failures 'connections' 'OK' (
        "tcp_connection_failures=$failures in $($sampleSeconds)s (a connection attempt that went from SYN-SENT or " +
        "SYN-RCVD back to CLOSED), since_boot=$(Get-Sum $after 'ConnectionFailures') (not graded)")
    $rows += New-MetricRow 'tcp_resets' $resets 'connections' 'OK' "tcp_resets=$resets in $($sampleSeconds)s, since_boot=$(Get-Sum $after 'ConnectionsReset') (not graded)"
    $established = Get-Sum $after 'ConnectionsEstablished'
    $rows += New-MetricRow 'tcp_established' $established 'connections' 'OK' "tcp_established=$established (not graded)"
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    $message = [string]$_.Exception.Message
    if ($message -match 'timed out|OperationTimeout|Invalid class|0x80041010') {
        ConvertTo-Json -InputObject @((New-MetricRow 'tcp_perf_counters' 'UNAVAILABLE' 'status' 'LOGGING' (
            "The Tcpip counters could not be read, so TCP health was not measured this time. A MONITORING gap on " +
            "the host. wmi_class=Win32_PerfRawData_Tcpip_TCPv4, error=$message"))) -Depth 4 -Compress
    }
    else {
        ConvertTo-Json -InputObject @((New-MetricRow 'tcp_retransmit' 'UNKNOWN' 'percent' 'UNKNOWN' $message)) -Depth 4 -Compress
    }
}
