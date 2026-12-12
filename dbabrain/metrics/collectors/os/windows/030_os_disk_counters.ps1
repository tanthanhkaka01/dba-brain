$ErrorActionPreference = 'Stop'
# OS_DISK_COUNTERS (Windows): each volume's I/O totals since boot, raw and ungraded (2.1.0).
#
# OS_DISK_LATENCY reads two samples two seconds apart once an hour: a spot reading. These are the
# totals Windows keeps, read once with no wait, so OS_DISK_LATENCY_INTERVAL (a store metric, plan
# audits/20261211_plan_metrics_read_from_the_store.md) subtracts two collections and grades the whole
# interval - reads and writes apart. Nothing here is graded: every row is LOGGING.
#
# One row per volume of Win32_PerfRawData_PerfDisk_LogicalDisk (C:, L:, a mount point - _Total and
# letterless HarddiskVolumeN left out, as 022), value reads + writes, and in the message:
#   reads_total / writes_total - DiskReadsPersec / DiskWritesPersec: 32-bit counts (count_bits=32), so a
#     busy volume's count wraps; the store metric takes a lower count with the same boot as one turn.
#   read_ms_total / write_ms_total - AvgDiskReadQueueLength / AvgDiskWriteQueueLength: 64-bit sums of the
#     time each read / write took, in 100 ns (the queue length is that sum over the elapsed time), here
#     in ms. Not "Avg. Disk sec/Read": its numerator is a 32-bit timer in performance-counter ticks, which
#     wraps in minutes on a busy volume - fine for 022's two seconds, useless for fifteen minutes.
#   counters_since - the last boot (Win32_OperatingSystem.LastBootUpTime): a pair across two is a reset.
#   counter_clock_s - the system's up time (PerfOS_System) when read: the interval is timed by the host.
# OS_PERF_DISKS / OS_PERF_SYSTEM name JSON files that stand for the two classes in the tests; nothing sets
# them on a host.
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
    $disks = Read-Fixture 'OS_PERF_DISKS'
    if ($null -eq $disks) { $disks = @(Get-CimInstance Win32_PerfRawData_PerfDisk_LogicalDisk -OperationTimeoutSec 20) }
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
    foreach ($disk in ($disks | Where-Object { $_.Name -ne '_Total' -and $_.Name -notlike 'HarddiskVolume*' } | Sort-Object Name)) {
        $reads = [double]$disk.DiskReadsPersec
        $writes = [double]$disk.DiskWritesPersec
        $readMs = Format-Number ([double]$disk.AvgDiskReadQueueLength / 10000)
        $writeMs = Format-Number ([double]$disk.AvgDiskWriteQueueLength / 10000)
        $rows += New-MetricRow $disk.Name (Format-Number ($reads + $writes)) 'ios' 'LOGGING' (
            "device=$($disk.Name), reads_total=$(Format-Number $reads), read_ms_total=$readMs, " +
            "writes_total=$(Format-Number $writes), write_ms_total=$writeMs, count_bits=32, " +
            "counters_since=$since, counter_clock_s=$clock, source=Win32_PerfRawData_PerfDisk_LogicalDisk, " +
            "note=cumulative_since_boot_subtract_two_collections")
    }
    if (-not $rows) { $rows = @(New-MetricRow 'disks' '0' 'ios' 'LOGGING' 'No volume in Win32_PerfRawData_PerfDisk_LogicalDisk.') }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    # Not a disk fault: the WMI performance provider did not answer, or PerfDisk is not registered
    # (`lodctr /R`, then restart the WMI service) - a monitoring gap, LOGGING, as 022 says it on the same
    # host (a Windows host answered "Invalid class" on the first run, 2026-12-11). Anything else is UNKNOWN.
    $message = [string]$_.Exception.Message
    $value = if ($message -match 'timed out|OperationTimeout') { 'TIMEOUT' } elseif ($message -match 'Invalid class|not found|0x80041010') { 'NOT_REGISTERED' } else { $null }
    if ($value) {
        $row = New-MetricRow 'disk_perf_counters' $value 'status' 'LOGGING' (
            "The PerfDisk counters could not be read ($value), so no I/O totals were stored this time. " +
            "A MONITORING gap on the host, not a disk fault. wmi_class=Win32_PerfRawData_PerfDisk_LogicalDisk, error=$message")
    }
    else { $row = New-MetricRow 'disks' 'UNKNOWN' 'ios' 'UNKNOWN' $message }
    ConvertTo-Json -InputObject @($row) -Depth 4 -Compress
}
