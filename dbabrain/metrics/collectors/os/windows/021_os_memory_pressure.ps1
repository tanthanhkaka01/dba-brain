$ErrorActionPreference = 'Stop'
# OS_MEMORY_PRESSURE (Windows): whether the host is short of memory, which OS_MEMORY_USAGE's
# percent used does not say - SQL Server takes what it is given, so "95 % used" is its normal state.
# The USE method's saturation and errors for memory, as Windows has them:
# - swapping: Memory\Pages/sec (pages read from and written to disk to resolve hard faults) over
#   OS_SAMPLE_SECONDS (2), from the raw class differenced. It also counts memory-mapped file reads, so
#   the limit is OS_PAGES_WARN_PER_SEC (1000, the long-standing guidance for a sustained rate), not the
#   Linux script's swap-only 100. Since 2.2 the rate is a WARNING only while the page file holds memory
#   (Paging File(_Total)\% Usage at OS_PAGEFILE_WARN_PERCENT, 5, or more): Windows does not split page
#   file I/O from mapped-file reads, and a host reading files fast with its page file empty is not
#   swapping. A SQL Server cluster node read 4045 pages/s - all in, none out - with 177 GB free and a
#   page file never used since boot (peak 0 MB). No page file: nothing can be swapped, and a real
#   shortage shows in commit_charge, available_mb and low_memory below.
# - commit_charge: committed bytes over the commit limit (RAM + page files), WARNING at
#   OS_COMMIT_WARN_PERCENT (90): at 100 every new allocation fails - Windows' way of running out.
# - low_memory_events: Resource-Exhaustion-Detector event 2004 ("Windows successfully diagnosed a low
#   virtual memory condition", which names the processes that used the most) in the System log over
#   OS_OOM_WINDOW_SECONDS (3600), WARNING from one - the counterpart of the Linux OOM kill. A log that
#   cannot be read says so rather than reading as none.
# Since 2.1.0 (audit 20261211 Windows gaps 6 and 10) - the OS's own shortage signal, which a SQL Server
# host's used % cannot be (SQL Server holds memory by design and gives it back on this very signal):
# - low_memory: QueryMemoryResourceNotification on the low-memory resource notification (Windows
#   Server 2003 and later), the flag SQL Server itself watches - CRITICAL while it is signalled.
# - available_mb: WARNING below OS_AVAILABLE_MB_WARN (256) - before the low-memory signal, which
#   Windows raises at a few tens of MB.
# - free_system_ptes: Free System Page Table Entries, WARNING below OS_FREE_PTES_WARN (5000, Zabbix's
#   line) - exhausted, a 32-bit kernel hangs; a 64-bit one has billions. pool_nonpaged_mb and
#   pool_paged_mb reported, not graded.
# OS_PERF_BEFORE / OS_PERF_AFTER (JSON for the two reads), OS_LOW_MEMORY_EVENTS (a count),
# OS_LOW_MEMORY_SIGNAL (0 / 1) and OS_PAGEFILE_PERCENT (the page file's % used) stand for the host in
# the tests; nothing sets them on a host.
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
function Read-Memory($FixtureVariable) {
    $fixture = [Environment]::GetEnvironmentVariable($FixtureVariable)
    if ($fixture) { return @(Get-Content -Raw -Path $fixture | ConvertFrom-Json)[0] }
    return @(Get-CimInstance Win32_PerfRawData_PerfOS_Memory -OperationTimeoutSec (Get-PerfTimeout))[0]
}
try {
    $sampleSeconds = Get-Setting 'OS_SAMPLE_SECONDS' 2
    $pagesWarn = Get-Setting 'OS_PAGES_WARN_PER_SEC' 1000
    $commitWarn = Get-Setting 'OS_COMMIT_WARN_PERCENT' 90
    $window = Get-Setting 'OS_OOM_WINDOW_SECONDS' 3600
    $rows = @()

    $before = Read-Memory 'OS_PERF_BEFORE'
    if (-not [Environment]::GetEnvironmentVariable('OS_PERF_AFTER')) { Start-Sleep -Seconds $sampleSeconds }
    $after = Read-Memory 'OS_PERF_AFTER'
    # Pages/sec is a counter: its raw value only grows, and the rate is its difference over the
    # sample's own clock (Timestamp_PerfTime ticks at Frequency_PerfTime).
    $frequency = [math]::Max([double]$after.Frequency_PerfTime, 1)
    $seconds = ([double]$after.Timestamp_PerfTime - [double]$before.Timestamp_PerfTime) / $frequency
    if ($seconds -le 0) { $seconds = [math]::Max($sampleSeconds, 1) }
    $pagesIn = [math]::Max(([double]$after.PagesInputPersec - [double]$before.PagesInputPersec) / $seconds, 0)
    $pagesOut = [math]::Max(([double]$after.PagesOutputPersec - [double]$before.PagesOutputPersec) / $seconds, 0)
    $pages = [math]::Round($pagesIn + $pagesOut, 2)
    $pagefileWarn = Get-Setting 'OS_PAGEFILE_WARN_PERCENT' 5
    $pagefileFixture = [Environment]::GetEnvironmentVariable('OS_PAGEFILE_PERCENT')
    if ($pagefileFixture) { $pagefilePct = [double]$pagefileFixture; $pagefileSeen = 'yes' }
    elseif ([Environment]::GetEnvironmentVariable('OS_PERF_AFTER')) { $pagefilePct = 0; $pagefileSeen = 'no page file' }
    else {
        # PercentUsage over its base is the cooked "% Usage"; no _Total instance means no page file.
        $pagefile = @(Get-CimInstance Win32_PerfRawData_PerfOS_PagingFile -Filter "Name='_Total'" -OperationTimeoutSec (Get-PerfTimeout))
        if ($pagefile.Count -gt 0 -and [double]$pagefile[0].PercentUsage_Base -gt 0) {
            $pagefilePct = [double]$pagefile[0].PercentUsage * 100 / [double]$pagefile[0].PercentUsage_Base
            $pagefileSeen = 'yes'
        }
        else { $pagefilePct = 0; $pagefileSeen = 'no page file' }
    }
    $pagefilePct = [math]::Round($pagefilePct, 2)
    $status = if ($pages -ge $pagesWarn -and $pagefilePct -ge $pagefileWarn) { 'WARNING' } else { 'OK' }
    $reading = if ($pages -ge $pagesWarn -and $pagefilePct -lt $pagefileWarn) {
        ' - the rate is file reads, not swapping: the page file holds next to nothing' } else { '' }
    $rows += New-MetricRow 'swapping' $pages 'pages/s' $status (
        "swapping=$pages pages/s (in=$([math]::Round($pagesIn, 2)), out=$([math]::Round($pagesOut, 2))) over " +
        "$([math]::Round($seconds, 1))s - Memory\Pages/sec, hard faults incl. mapped files, warn_at=$pagesWarn, " +
        "pagefile_used_pct=$pagefilePct ($pagefileSeen), pagefile_warn_at=$pagefileWarn$reading")

    $committed = [double]$after.CommittedBytes
    $limit = [double]$after.CommitLimit
    if ($limit -gt 0) {
        $percent = [math]::Round($committed * 100 / $limit, 2)
        $status = if ($percent -ge $commitWarn) { 'WARNING' } else { 'OK' }
        $rows += New-MetricRow 'commit_charge' $percent 'percent' $status (
            "commit_charge=$percent% (committed_gb=$([math]::Round($committed / 1GB, 2)) of " +
            "commit_limit_gb=$([math]::Round($limit / 1GB, 2)), RAM + page files), warn_at=$commitWarn%")
    }

    $override = [Environment]::GetEnvironmentVariable('OS_LOW_MEMORY_EVENTS')
    try {
        if ($override) { $events = @(1..[int]$override) }
        elseif ([Environment]::GetEnvironmentVariable('OS_PERF_AFTER')) { $events = @() }
        else {
            $since = (Get-Date).AddSeconds(-$window)
            $events = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 2004; StartTime = $since } -ErrorAction SilentlyContinue |
                Where-Object { $_.ProviderName -eq 'Microsoft-Windows-Resource-Exhaustion-Detector' })
        }
        $status = if ($events.Count -gt 0) { 'WARNING' } else { 'OK' }
        $rows += New-MetricRow 'low_memory_events' $events.Count 'events' $status (
            "low_memory_events=$($events.Count) in the last $($window)s (Resource-Exhaustion-Detector 2004: a low " +
            "virtual memory condition, the event names the processes that used the most)")
    }
    catch {
        $rows += New-MetricRow 'low_memory_events' 'n/a' 'events' 'LOGGING' ("not read: the System log cannot be read here, low memory events not counted. " + $_.Exception.Message)
    }
    $availableWarn = Get-Setting 'OS_AVAILABLE_MB_WARN' 256
    $available = [math]::Round([double]$after.AvailableMBytes, 0)
    $status = if ($available -lt $availableWarn) { 'WARNING' } else { 'OK' }
    $rows += New-MetricRow 'available_mb' $available 'MB' $status "available_mb=$available, warn_below=$availableWarn"

    $signal = [Environment]::GetEnvironmentVariable('OS_LOW_MEMORY_SIGNAL')
    try {
        if (-not $signal) {
            if ([Environment]::GetEnvironmentVariable('OS_PERF_AFTER')) { $signal = '0' }
            else {
                # The notification object is the kernel's; asking it changes nothing on the host.
                Add-Type -Namespace DbaBrain -Name MemoryNotification -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)]
public static extern System.IntPtr CreateMemoryResourceNotification(int notificationType);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool QueryMemoryResourceNotification(System.IntPtr handle, out bool state);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool CloseHandle(System.IntPtr handle);
'@
                $handle = [DbaBrain.MemoryNotification]::CreateMemoryResourceNotification(0)
                $state = $false
                $asked = [DbaBrain.MemoryNotification]::QueryMemoryResourceNotification($handle, [ref]$state)
                [void][DbaBrain.MemoryNotification]::CloseHandle($handle)
                if (-not $asked) { throw 'QueryMemoryResourceNotification failed' }
                $signal = if ($state) { '1' } else { '0' }
            }
        }
        if ($signal -eq '1') {
            $rows += New-MetricRow 'low_memory' 1 'signal' 'CRITICAL' (
                "low_memory=yes: Windows signals low physical memory now (the low-memory resource notification " +
                "SQL Server watches) - processes are being trimmed; available_mb=$available")
        }
        else {
            $rows += New-MetricRow 'low_memory' 0 'signal' 'OK' "low_memory=no (the low-memory resource notification is not signalled)"
        }
    }
    catch {
        $rows += New-MetricRow 'low_memory' 'n/a' 'signal' 'LOGGING' ("not read: the low-memory notification could not be asked. " + $_.Exception.Message)
    }

    $ptes = [double]$after.FreeSystemPageTableEntries
    if ($after.PSObject.Properties['FreeSystemPageTableEntries'] -and $null -ne $after.FreeSystemPageTableEntries) {
        $ptesWarn = Get-Setting 'OS_FREE_PTES_WARN' 5000
        $status = if ($ptes -lt $ptesWarn) { 'WARNING' } else { 'OK' }
        $rows += New-MetricRow 'free_system_ptes' $ptes 'entries' $status (
            "free_system_ptes=$ptes, warn_below=$ptesWarn, pool_nonpaged_mb=$([math]::Round([double]$after.PoolNonpagedBytes / 1MB, 1)), " +
            "pool_paged_mb=$([math]::Round([double]$after.PoolPagedBytes / 1MB, 1)) (pools not graded)")
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    $message = [string]$_.Exception.Message
    if ($message -match 'timed out|OperationTimeout|Invalid class|0x80041010') {
        ConvertTo-Json -InputObject @((New-MetricRow 'memory_perf_counters' 'UNAVAILABLE' 'status' 'LOGGING' (
            "The PerfOS memory counters could not be read, so memory pressure was not measured this time. A " +
            "MONITORING gap on the host. wmi_class=Win32_PerfRawData_PerfOS_Memory, error=$message"))) -Depth 4 -Compress
    }
    else {
        ConvertTo-Json -InputObject @((New-MetricRow 'swapping' 'UNKNOWN' 'pages/s' 'UNKNOWN' $message)) -Depth 4 -Compress
    }
}
