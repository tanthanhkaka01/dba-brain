$ErrorActionPreference = 'Stop'
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{
        metric_item = [string]$Item
        metric_value = [string]$Value
        metric_unit = [string]$Unit
        status = [string]$Status
        message = [string]$Message
    }
}
try {
    $samples = (Get-Counter '\Processor(_Total)\% Processor Time' -SampleInterval 1 -MaxSamples 3).CounterSamples
    $cpuUsage = [math]::Round((($samples | Measure-Object CookedValue -Average).Average), 2)
    $status = if ($cpuUsage -ge 90) { 'CRITICAL' } elseif ($cpuUsage -ge 80) { 'WARNING' } else { 'OK' }

    # One Win32_Processor per socket, each with its own counts. A virtual machine can present
    # sockets of different sizes (8 + 6 + 3 cores on one guest of the estate, 2026-10-26), so the
    # sockets are written one by one, in DeviceID order, and nothing reading the row has to assume
    # they are alike.
    $cpus = @(Get-CimInstance Win32_Processor | Sort-Object { [int]($_.DeviceID -replace '\D', '') })
    $model = ($cpus | Select-Object -First 1).Name
    $sockets = $cpus.Count
    $cores = ($cpus | Measure-Object -Property NumberOfCores -Sum).Sum
    $logical = ($cpus | Measure-Object -Property NumberOfLogicalProcessors -Sum).Sum
    $coresPerSocket = ($cpus | ForEach-Object { $_.NumberOfCores }) -join '+'
    $logicalPerSocket = ($cpus | ForEach-Object { $_.NumberOfLogicalProcessors }) -join '+'
    $rows = @(New-MetricRow 'cpu_usage' $cpuUsage 'percent' $status "Average CPU usage is $cpuUsage percent. model=$model, sockets=$sockets, cores=$cores, cores_per_socket=$coresPerSocket, logical_per_socket=$logicalPerSocket, logical_cpus=$logical")

    # Queue length is the Windows stand-in for load average: sustained > 2 threads per
    # logical CPU means runnable threads are waiting on the scheduler.
    try {
        $queue = [math]::Round([double]((Get-Counter '\System\Processor Queue Length').CounterSamples[0].CookedValue), 2)
        $queueStatus = if ($logical -gt 0 -and $queue -ge (2 * $logical)) { 'WARNING' } else { 'OK' }
        $rows += New-MetricRow 'processor_queue_length' $queue 'threads' $queueStatus "Processor queue length is $queue over $logical logical CPUs."
    }
    catch {
        $rows += New-MetricRow 'processor_queue_length' 'UNKNOWN' 'threads' 'UNKNOWN' $_.Exception.Message
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'cpu_usage' 'UNKNOWN' 'percent' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
