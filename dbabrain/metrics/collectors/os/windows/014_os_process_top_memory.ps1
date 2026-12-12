$ErrorActionPreference = 'Stop'
# OS_PROCESS_TOP_MEMORY (Windows): the top OS_TOP_N (5) process names by working set, WARNING when one
# name holds OS_PROCESS_MEMORY_WARN_PERCENT (60) of RAM - except a database engine's process
# (OS_DB_PROCESS_NAMES, * patterns), LOGGING since 2.1.0 (audit 20261211 Windows (d) 5): a dedicated
# SQL Server host's sqlservr is expected above the line, and with Lock Pages in Memory its locked
# pages are not in the working set at all, so the figure is also not the engine's size.
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
try {
    $topN = 5
    if ($env:OS_TOP_N) { $topN = [int]$env:OS_TOP_N }
    $warnPercent = Get-Setting 'OS_PROCESS_MEMORY_WARN_PERCENT' 60
    $dbNames = @('sqlservr', 'oracle', 'postgres', 'mysqld', 'mariadbd')
    if ($env:OS_DB_PROCESS_NAMES) { $dbNames = @($env:OS_DB_PROCESS_NAMES -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
    $totalKb = [double](Get-CimInstance Win32_OperatingSystem).TotalVisibleMemorySize
    $totalMb = if ($totalKb -gt 0) { $totalKb / 1KB } else { 0 }

    # Group by process name: an application that runs many worker processes (an AOS host is
    # the case in point) is one line, not N lines each below the reporting threshold.
    $grouped = Get-Process | Group-Object ProcessName | ForEach-Object {
        [pscustomobject]@{
            Name = $_.Name
            MemoryMb = [math]::Round((($_.Group | Measure-Object -Property WorkingSet64 -Sum).Sum) / 1MB, 2)
            Count = $_.Count
        }
    }
    $rows = @()
    foreach ($proc in ($grouped | Sort-Object MemoryMb -Descending | Select-Object -First $topN)) {
        $memoryPercent = if ($totalMb -gt 0) { [math]::Round(($proc.MemoryMb / $totalMb) * 100, 2) } else { 0 }
        $status = if ($memoryPercent -ge $warnPercent) { 'WARNING' } else { 'OK' }
        $note = ''
        $name = $proc.Name
        if ($status -ne 'OK' -and @($dbNames | Where-Object { $name -like $_ }).Count -gt 0) {
            $note = ", graded=LOGGING not $status (a database engine holds memory by design; OS_MEMORY_PRESSURE grades a shortage)"
            $status = 'LOGGING'
        }
        $rows += New-MetricRow $proc.Name $proc.MemoryMb 'MB' $status ("process=" + $proc.Name + ", memory_mb=" + $proc.MemoryMb + ", memory_percent=$memoryPercent, process_count=" + $proc.Count + $note)
    }
    if (-not $rows) { $rows = @(New-MetricRow 'top_memory' '0' 'MB' 'OK' 'No process was returned.') }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'top_memory' 'UNKNOWN' 'MB' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
