$ErrorActionPreference = 'Stop'
# OS_SERVICE_STATUS (Windows): each service named in OS_SERVICE_NAMES (not Running CRITICAL, not found
# WARNING), and since 2.1.0 an auto_services row (audit 20261211 Windows gap 4): every service set
# to start automatically that is not running - WARNING from one, once the host has been up
# OS_SERVICE_BOOT_GRACE_SECONDS (600; before that LOGGING: services are still starting). Left out as
# Zabbix's Windows template leaves them out: delayed-start and trigger-start services (they stop by
# design when there is nothing to do) and the names in OS_AUTO_SERVICES_IGNORE (comma separated, *
# patterns; Zabbix's defaults: RemoteRegistry, MMCSS, gupdate, SysmonLog, the clr_optimization ones).
# Read from Win32_Service and the service's registry key, as the login is.
# OS_SERVICES_FIXTURE (JSON: Name, DisplayName, State, Delayed, Trigger) and OS_UPTIME_SECONDS stand
# for the host in the tests; nothing sets them on a host.
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
try {
    $names = @($env:OS_SERVICE_NAMES -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if (-not $names) { $names = @('WinRM', 'W32Time') }
    $rows = @()
    foreach ($name in $names) {
        # A configured entry may be the service name (AOS60$01), the display name, or a
        # wildcard pattern ("*Dynamics AX Object Server*") — an operator knows the display
        # name, and instance-numbered services are only addressable by pattern. Every match
        # becomes its own row, so a host running several AOS instances reports each one.
        $services = @(Get-Service -Name $name -ErrorAction SilentlyContinue)
        if ($services.Count -eq 0) {
            $services = @(Get-Service -DisplayName $name -ErrorAction SilentlyContinue)
        }
        if ($services.Count -eq 0) {
            $rows += New-MetricRow $name 'NOT_FOUND' 'status' 'WARNING' "Service $name was not found."
            continue
        }
        foreach ($service in $services) {
            $status = if ($service.Status -eq 'Running') { 'OK' } else { 'CRITICAL' }
            $item = if ($service.DisplayName) { $service.DisplayName } else { $service.Name }
            $rows += New-MetricRow $item $service.Status 'status' $status "Service $item status is $($service.Status). service_name=$($service.Name), configured_as=$name"
        }
    }

    try {
        $grace = Get-Setting 'OS_SERVICE_BOOT_GRACE_SECONDS' 600
        $ignore = @('RemoteRegistry', 'MMCSS', 'gupdate', 'SysmonLog', 'clr_optimization_v2.0.50727_32', 'clr_optimization_v4.0.30319_32')
        if ($env:OS_AUTO_SERVICES_IGNORE) { $ignore = @($env:OS_AUTO_SERVICES_IGNORE -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
        $fixture = [Environment]::GetEnvironmentVariable('OS_SERVICES_FIXTURE')
        if ($fixture) {
            # Parenthesised: Windows PowerShell's ConvertFrom-Json hands an array on as one object.
            $stopped = @((Get-Content -Raw -Path $fixture | ConvertFrom-Json) | ForEach-Object { $_ })
            $uptime = [double]$env:OS_UPTIME_SECONDS
        }
        else {
            $stopped = @(Get-CimInstance Win32_Service -Filter "StartMode='Auto' AND State<>'Running'" | ForEach-Object {
                $key = "HKLM:\SYSTEM\CurrentControlSet\Services\$($_.Name)"
                $delayed = $false
                try { $delayed = ((Get-ItemProperty -Path $key -Name DelayedAutostart -ErrorAction Stop).DelayedAutostart -eq 1) } catch { }
                New-Object PSObject -Property @{ Name = $_.Name; DisplayName = $_.DisplayName; State = $_.State
                    Delayed = $delayed; Trigger = (Test-Path "$key\TriggerInfo") }
            })
            $boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
            $uptime = ((Get-Date) - $boot).TotalSeconds
        }
        $counted = @(); $delayedCount = 0; $triggerCount = 0; $ignored = @()
        foreach ($service in $stopped) {
            if ($service.Delayed) { $delayedCount++; continue }
            if ($service.Trigger) { $triggerCount++; continue }
            if (@($ignore | Where-Object { $service.Name -like $_ -or $service.DisplayName -like $_ }).Count -gt 0) { $ignored += $service.Name; continue }
            $counted += $service
        }
        $listed = ($counted | ForEach-Object { "$($_.DisplayName) ($($_.Name)) $($_.State)" }) -join '; '
        $left = "delayed_start_left_out=$delayedCount, trigger_start_left_out=$triggerCount, ignored=$(@($ignored).Count)"
        if ($counted.Count -eq 0) {
            $rows += New-MetricRow 'auto_services' 0 'services' 'OK' "Every automatic service is running. $left"
        }
        elseif ($uptime -lt $grace) {
            $rows += New-MetricRow 'auto_services' $counted.Count 'services' 'LOGGING' (
                "$($counted.Count) automatic service(s) not running, but the host started $([math]::Round($uptime)) s ago " +
                "(grace $grace s): $listed. $left")
        }
        else {
            $rows += New-MetricRow 'auto_services' $counted.Count 'services' 'WARNING' (
                "$($counted.Count) automatic service(s) not running: $listed. Start it or set it to Manual if it is not needed; " +
                "OS_AUTO_SERVICES_IGNORE leaves a name out. $left")
        }
    }
    catch {
        $rows += New-MetricRow 'auto_services' 'n/a' 'services' 'LOGGING' ("not read: the automatic services could not be listed. " + $_.Exception.Message)
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'service_status' 'UNKNOWN' 'status' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
