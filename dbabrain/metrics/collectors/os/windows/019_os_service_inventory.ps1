$ErrorActionPreference = 'Stop'
# OS_SERVICE_INVENTORY (Windows): every running service, with the CPU and memory of its process tree,
# and one 'services' row counting the rest. Kept for watching (LOGGING), never an alert:
# OS_SERVICE_STATUS is the one that grades the services an operator named.
#
# One row per running service, the service's own name as the item (stable across display-name
# changes), the working set of its process TREE as the value: the service's process and every
# process it started, down the tree. A Dynamics 365 on-premises AOS (2026-12-10) runs
# its load as Service Fabric children - AXService.exe at 29 GB under FabricHostSvc's 30 MB - so the
# service's own process alone would miss the whole ERP. The process's own figures stay in the
# message (process_memory_mb, process_cpu_percent). A child is taken only when it was created after
# its parent, or a reused parent pid would pull a stranger into the tree. A shared svchost holds
# several services: each carries the same figures and says how many services share it
# (services_in_process), so a reader never adds them up as if they were separate.
# Stopped services are not one row each - a Windows server has a hundred and more, all reading 0 -
# but the 'services' row names the ones set to start automatically that are not running.
#
# CPU% is a 1-second delta of each process's accumulated CPU time over the logical CPU count (the
# 0-100 Task Manager scale), as OS_PROCESS_TOP_CPU reads it: per-process perf counters failed
# outright on ORGAOS01 and are fragile across locales.
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
try {
    $logical = (Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors
    if (-not $logical -or $logical -lt 1) { $logical = 1 }
    $services = @(Get-CimInstance Win32_Service)
    $running = @($services | Where-Object { $_.State -eq 'Running' })

    $before = @{}
    foreach ($proc in (Get-Process)) {
        if ($proc.CPU -ne $null) { $before[$proc.Id] = [double]$proc.CPU }
    }
    $elapsed = [System.Diagnostics.Stopwatch]::StartNew()
    Start-Sleep -Seconds 1
    $elapsed.Stop()
    $seconds = [math]::Max($elapsed.Elapsed.TotalSeconds, 0.001)
    $cpu = @{}
    $memory = @{}
    foreach ($proc in (Get-Process)) {
        $memory[$proc.Id] = [math]::Round([double]$proc.WorkingSet64 / 1MB, 2)
        if ($proc.CPU -eq $null -or -not $before.ContainsKey($proc.Id)) { continue }
        $delta = [double]$proc.CPU - $before[$proc.Id]
        if ($delta -lt 0) { $delta = 0 }
        $cpu[$proc.Id] = [math]::Round(($delta / $seconds / $logical) * 100, 2)
    }
    $sharing = @{}
    $servicePids = @{}
    foreach ($service in $running) {
        $processId = [int]$service.ProcessId
        if ($processId -gt 0) { $sharing[$processId] = 1 + [int]$sharing[$processId]; $servicePids[$processId] = $true }
    }
    # The process tree: children by parent, each child created after its parent. A child that is
    # itself a service's process belongs to that service, not to the one that started it.
    $created = @{}
    $children = @{}
    $names = @{}
    $processes = @(Get-CimInstance Win32_Process)
    foreach ($proc in $processes) { $created[[int]$proc.ProcessId] = $proc.CreationDate; $names[[int]$proc.ProcessId] = $proc.Name }
    foreach ($proc in $processes) {
        $child = [int]$proc.ProcessId
        $parent = [int]$proc.ParentProcessId
        if ($child -eq $parent -or $child -le 0 -or $servicePids.ContainsKey($child)) { continue }
        if (-not $created.ContainsKey($parent) -or $created[$parent] -gt $proc.CreationDate) { continue }
        if (-not $children.ContainsKey($parent)) { $children[$parent] = New-Object System.Collections.ArrayList }
        [void]$children[$parent].Add($child)
    }

    $rows = @()
    foreach ($service in ($running | Sort-Object Name)) {
        $processId = [int]$service.ProcessId
        $tree = New-Object System.Collections.ArrayList
        if ($processId -gt 0) {
            $queue = New-Object System.Collections.Queue
            $queue.Enqueue($processId)
            $seen = @{}
            while ($queue.Count -gt 0) {
                $current = [int]$queue.Dequeue()
                if ($seen.ContainsKey($current)) { continue }
                $seen[$current] = $true
                [void]$tree.Add($current)
                if ($children.ContainsKey($current)) { foreach ($next in $children[$current]) { $queue.Enqueue($next) } }
            }
        }
        $treeMemory = 0.0; $treeCpu = 0.0; $cpuKnown = $false; $largest = ''; $largestMb = -1.0
        foreach ($member in $tree) {
            if ($memory.ContainsKey($member)) {
                $treeMemory += [double]$memory[$member]
                if ($member -ne $processId -and [double]$memory[$member] -gt $largestMb) { $largestMb = [double]$memory[$member]; $largest = $names[$member] }
            }
            if ($cpu.ContainsKey($member)) { $treeCpu += [double]$cpu[$member]; $cpuKnown = $true }
        }
        $processMemory = if ($memory.ContainsKey($processId)) { $memory[$processId] } else { 'n/a' }
        $processCpu = if ($cpu.ContainsKey($processId)) { $cpu[$processId] } else { 'n/a' }
        $cpuPercent = if ($cpuKnown) { [math]::Round($treeCpu, 2) } else { 'n/a' }
        $memoryMb = [math]::Round($treeMemory, 2)
        $childText = if ($tree.Count -gt 1) { ", largest_child=" + $largest + " " + [math]::Round($largestMb, 2) + " MB" } else { "" }
        $rows += New-MetricRow $service.Name $memoryMb 'MB' 'LOGGING' ("display_name=" + $service.DisplayName + ", state=Running, start_mode=" + $service.StartMode + ", pid=" + $processId + ", cpu_percent=" + $cpuPercent + ", memory_mb=" + $memoryMb + ", processes=" + $tree.Count + $childText + ", process_cpu_percent=" + $processCpu + ", process_memory_mb=" + $processMemory + ", services_in_process=" + [int]$sharing[$processId] + ", logical_cpus=" + $logical)
    }
    $stoppedAuto = @($services | Where-Object { $_.State -ne 'Running' -and $_.StartMode -eq 'Auto' } | Sort-Object Name | ForEach-Object { $_.Name })
    $named = ($stoppedAuto | Select-Object -First 20) -join ', '
    if ($stoppedAuto.Count -gt 20) { $named += ", ... (" + ($stoppedAuto.Count - 20) + " more)" }
    $rows += New-MetricRow 'services' $running.Count 'services' 'LOGGING' ("running=" + $running.Count + ", not_running=" + ($services.Count - $running.Count) + ", total=" + $services.Count + ", auto_start_not_running=" + $stoppedAuto.Count + $(if ($named) { ": " + $named } else { "" }))
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'services' 'UNKNOWN' 'services' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
