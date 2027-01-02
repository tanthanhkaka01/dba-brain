$ErrorActionPreference = 'Stop'
# OS_MEMORY_USAGE (Windows): physical memory used, WARNING 85 / CRITICAL 95; page file used WARNING 90.
# On a host that runs SQL Server the used % is LOGGING (2.1.0): SQL Server takes most memory by design
# and gives it back when Windows signals low memory (Microsoft, "Monitor memory usage"), so 95 % used
# is its normal state; OS_MEMORY_PRESSURE grades the signal itself (low_memory, available_mb, commit
# charge). SQL Server is known from the target (DBABRAIN_DB_TYPE) or from a sqlservr process on the
# host - read, never assumed. OS_MEMORY_FIXTURE (JSON: TotalVisibleMemorySize, FreePhysicalMemory, kB; PageFiles)
# and OS_SQLSERVR_RUNNING (0 / 1) stand for the host in the tests; nothing sets them on a host.
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
try {
    # Physical memory (what an operator reads as "RAM used"), not committed bytes.
    $fixture = [Environment]::GetEnvironmentVariable('OS_MEMORY_FIXTURE')
    if ($fixture) { $os = Get-Content -Raw -Path $fixture | ConvertFrom-Json }
    else { $os = Get-CimInstance Win32_OperatingSystem }
    $totalGb = [math]::Round([double]$os.TotalVisibleMemorySize / 1MB, 2)
    $availableGb = [math]::Round([double]$os.FreePhysicalMemory / 1MB, 2)
    $usedGb = [math]::Round($totalGb - $availableGb, 2)
    $usedPercent = if ($totalGb -gt 0) { [math]::Round(($usedGb / $totalGb) * 100, 2) } else { 0 }
    $status = if ($usedPercent -ge 95) { 'CRITICAL' } elseif ($usedPercent -ge 85) { 'WARNING' } else { 'OK' }
    $sqlHost = ''
    $running = [Environment]::GetEnvironmentVariable('OS_SQLSERVR_RUNNING')
    if ($env:DBABRAIN_DB_TYPE -eq 'sqlserver') { $sqlHost = 'the target is SQL Server' }
    elseif ($running -eq '1' -or (-not $running -and @(Get-Process -Name sqlservr -ErrorAction SilentlyContinue).Count -gt 0)) {
        $sqlHost = 'a sqlservr process runs here'
    }
    $note = ''
    if ($sqlHost -and $status -ne 'OK') {
        $note = " Graded LOGGING, not ${status}: $sqlHost, and SQL Server holds memory by design - OS_MEMORY_PRESSURE grades a shortage."
        $status = 'LOGGING'
    }
    $sqlFlag = if ($sqlHost) { 'yes' } else { 'no' }
    $rows = @(New-MetricRow 'memory_usage' $usedPercent 'percent' $status "Memory usage is $usedPercent percent.$note total_gb=$totalGb, used_gb=$usedGb, available_gb=$availableGb, sql_server_host=$sqlFlag")

    # The percentage alone cannot be charted against capacity: 60% of 8 GB and 60% of 512 GB are
    # different problems. The absolute figure is its own row so it has its own series.
    $usedMb = [math]::Round($usedGb * 1024, 0)
    $totalMb = [math]::Round($totalGb * 1024, 0)
    $rows += New-MetricRow 'memory_used_mb' $usedMb 'MB' 'OK' "Memory used is $usedMb MB of $totalMb MB."

    # Pagefile is the Windows equivalent of swap.
    try {
        # The list is made here and not handed out of an `if`: that gives one object where there is one, and the Count of
        # a CimInstance is empty in PowerShell 5.1 - so a host with one page file, 67 of 69, was said to have none, and a
        # page file that was full was never told.
        $page = @()
        if (-not $fixture) { $page = @(Get-CimInstance Win32_PageFileUsage) }
        elseif ($os.PageFiles) { $page = @($os.PageFiles) }
        if ($page.Count -gt 0) {
            $pageTotalGb = [math]::Round((($page | Measure-Object -Property AllocatedBaseSize -Sum).Sum) / 1KB, 2)
            $pageUsedGb = [math]::Round((($page | Measure-Object -Property CurrentUsage -Sum).Sum) / 1KB, 2)
            $pagePercent = if ($pageTotalGb -gt 0) { [math]::Round(($pageUsedGb / $pageTotalGb) * 100, 2) } else { 0 }
            $pageStatus = if ($pagePercent -ge 90) { 'WARNING' } else { 'OK' }
            $rows += New-MetricRow 'pagefile_usage' $pagePercent 'percent' $pageStatus "Pagefile usage is $pagePercent percent. swap_total_gb=$pageTotalGb, swap_used_gb=$pageUsedGb"
        }
        else {
            $rows += New-MetricRow 'pagefile_usage' '0' 'percent' 'OK' 'swap_total_gb=0, swap_used_gb=0; no pagefile is configured.'
        }
    }
    catch {
        $rows += New-MetricRow 'pagefile_usage' 'UNKNOWN' 'percent' 'UNKNOWN' $_.Exception.Message
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'memory_usage' 'UNKNOWN' 'percent' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
