$ErrorActionPreference = 'Stop'
# OS_DISK_LATENCY (Windows): how long each volume takes to answer, which OS_DISK_USAGE's
# throughput and queue length do not show - the USE method's saturation question for storage, and on
# a SQL Server host the first thing to read when queries wait on PAGEIOLATCH / WRITELOG.
#
# One row per volume (2.1.0: LogicalDisk - C:, L:, a mount point - so a slow log volume is named, not
# "1 D: E:"; _Total and letterless HarddiskVolumeN left out) from two reads of
# Win32_PerfRawData_PerfDisk_LogicalDisk OS_SAMPLE_SECONDS (2) apart - the raw class, as 003 reads it:
# Get-Counter's cooked values failed outright on one host of the estate. "Avg. Disk sec/Read" is an
# average timer: its numerator counts ticks of Frequency_PerfTime and its _Base counts the I/Os, so
#   ms per read = (d AvgDisksecPerRead / Frequency_PerfTime) / d AvgDisksecPerRead_Base * 1000.
# Reads and writes are graded apart (2.1.0, audit 20261211 Windows gap 2 and (d) 1): read_ms and
# write_ms, each once the sample held OS_DISK_MIN_IOS (10) I/Os of its kind, WARNING at
# OS_DISK_AWAIT_WARN_MS (20 - Zabbix; Microsoft: consistently above 10-15 ms is a SQL Server I/O
# problem), CRITICAL at OS_DISK_AWAIT_CRITICAL_MS (50). The value is the worse of the two graded (the
# combined await when neither was), the message says which. The same names and limits as Linux.
# The sample is two seconds once an interval - a spot reading. The since-boot totals (reads_total,
# read_ms_total, writes_total, write_ms_total) are in the message; the interval between two reads is
# graded by OS_DISK_LATENCY_INTERVAL from OS_DISK_COUNTERS (a store metric, 2.1.0; 64-bit time sums there).
# - the volume's current queue in the message, not graded.
# OS_PERF_BEFORE / OS_PERF_AFTER name JSON files that stand for the two reads in the tests; nothing
# sets them on a host.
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
function Read-Disks($FixtureVariable) {
    $fixture = [Environment]::GetEnvironmentVariable($FixtureVariable)
    if ($fixture) { return @(Get-Content -Raw -Path $fixture | ConvertFrom-Json) }
    return @(Get-CimInstance Win32_PerfRawData_PerfDisk_LogicalDisk -OperationTimeoutSec (Get-PerfTimeout))
}
try {
    $sampleSeconds = Get-Setting 'OS_SAMPLE_SECONDS' 2
    $warnMs = Get-Setting 'OS_DISK_AWAIT_WARN_MS' 20
    $criticalMs = Get-Setting 'OS_DISK_AWAIT_CRITICAL_MS' 50
    $minIos = Get-Setting 'OS_DISK_MIN_IOS' 10
    $rows = @()
    $before = @()
    $after = @()
    try {
        $before = Read-Disks 'OS_PERF_BEFORE'
        if (-not [Environment]::GetEnvironmentVariable('OS_PERF_AFTER')) { Start-Sleep -Seconds $sampleSeconds }
        $after = Read-Disks 'OS_PERF_AFTER'
    }
    catch {
        # Not a slow disk: the WMI performance provider did not answer, or PerfDisk is not registered
        # (`lodctr /R`, then restart the WMI service) - logged as a monitoring gap, as 003 does.
        $message = [string]$_.Exception.Message
        $value = if ($message -match 'timed out|OperationTimeout') { 'TIMEOUT' } elseif ($message -match 'Invalid class|not found|0x80041010') { 'NOT_REGISTERED' } else { $null }
        if ($value) {
            $rows += New-MetricRow 'disk_perf_counters' $value 'status' 'LOGGING' (
                "The PerfDisk counters could not be read ($value), so disk latency was not measured this time. " +
                "A MONITORING gap on the host, not a disk fault. wmi_class=Win32_PerfRawData_PerfDisk_LogicalDisk, error=$message")
        }
        else { throw }
    }
    function Get-Grade($Ms) { if ($Ms -ge $criticalMs) { 'CRITICAL' } elseif ($Ms -ge $warnMs) { 'WARNING' } else { 'OK' } }
    $rank = @{ 'OK' = 0; 'WARNING' = 1; 'CRITICAL' = 2 }
    $shown = { param($disk) $disk.Name -ne '_Total' -and $disk.Name -notlike 'HarddiskVolume*' }
    $first = @{}
    foreach ($disk in $before) { if (& $shown $disk) { $first[[string]$disk.Name] = $disk } }
    foreach ($disk in ($after | Where-Object { & $shown $_ } | Sort-Object Name)) {
        $was = $first[[string]$disk.Name]
        if (-not $was) { continue }
        $frequency = [double]$disk.Frequency_PerfTime
        if ($frequency -le 0) { $frequency = 1 }
        $reads = [double]$disk.AvgDisksecPerRead_Base - [double]$was.AvgDisksecPerRead_Base
        $writes = [double]$disk.AvgDisksecPerWrite_Base - [double]$was.AvgDisksecPerWrite_Base
        $readSeconds = ([double]$disk.AvgDisksecPerRead - [double]$was.AvgDisksecPerRead) / $frequency
        $writeSeconds = ([double]$disk.AvgDisksecPerWrite - [double]$was.AvgDisksecPerWrite) / $frequency
        if ($reads -lt 0 -or $writes -lt 0 -or $readSeconds -lt 0 -or $writeSeconds -lt 0) { continue }
        $ios = $reads + $writes
        $await = if ($ios -gt 0) { [math]::Round(($readSeconds + $writeSeconds) * 1000 / $ios, 2) } else { 0 }
        $readMs = if ($reads -gt 0) { [math]::Round($readSeconds * 1000 / $reads, 2) } else { 0 }
        $writeMs = if ($writes -gt 0) { [math]::Round($writeSeconds * 1000 / $writes, 2) } else { 0 }
        $iops = [math]::Round($ios / [math]::Max($sampleSeconds, 1), 1)
        $status = 'OK'; $value = $await; $on = "none (fewer than $minIos reads and $minIos writes)"
        if ($reads -ge $minIos) { $status = Get-Grade $readMs; $value = $readMs; $on = 'read' }
        if ($writes -ge $minIos) {
            $writeStatus = Get-Grade $writeMs
            if ($on -notlike 'read' -or $rank[$writeStatus] -gt $rank[$status] -or ($rank[$writeStatus] -eq $rank[$status] -and $writeMs -gt $value)) {
                $status = $writeStatus; $value = $writeMs; $on = 'write'
            }
        }
        $totals = "reads_total=$([double]$disk.AvgDisksecPerRead_Base), " +
            "read_ms_total=$([math]::Round([double]$disk.AvgDisksecPerRead * 1000 / $frequency, 0)), " +
            "writes_total=$([double]$disk.AvgDisksecPerWrite_Base), " +
            "write_ms_total=$([math]::Round([double]$disk.AvgDisksecPerWrite * 1000 / $frequency, 0)), timer_bits=32 (the ms totals wrap)"
        $rows += New-MetricRow $disk.Name $value 'ms' $status (
            "device=$($disk.Name), graded_on=$on, r_await_ms=$readMs, w_await_ms=$writeMs, await_ms=$await, " +
            "reads_in_sample=$reads, writes_in_sample=$writes, iops=$iops, " +
            "queue=$([double]$disk.CurrentDiskQueueLength), ios_in_sample=$ios, warn_at_ms=$warnMs, critical_at_ms=$criticalMs, $totals")
    }
    if (-not $rows) { $rows = @(New-MetricRow 'disks' 'UNKNOWN' 'ms' 'UNKNOWN' 'No volume was read twice.') }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'disks' 'UNKNOWN' 'ms' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
