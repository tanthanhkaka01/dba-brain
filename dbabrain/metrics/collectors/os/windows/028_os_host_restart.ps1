$ErrorActionPreference = 'Stop'
# HOST_RESTART (Windows): every start of the host in the last OS_RESTART_LOOKBACK_HOURS (24), each one an
# event row - when it went down, when it came back, who or what asked and why - from the System log.
#
# A Windows database host once installed Windows Update and restarted twice in working hours; Telegram carried
# only "Connection failed" on metric after metric, and nothing said "the host restarted, from when to when, by
# whom". Every restart is CRITICAL: whether it was planned cannot be read.
#
# What is read, and only that (nothing guessed):
# - up:   Microsoft-Windows-Kernel-General 12 ("The operating system started"), else EventLog 6005; the
#         current boot is also Win32_OperatingSystem.LastBootUpTime, should the log have been cleared.
# - down: Kernel-General 13 ("The operating system is shutting down") between the previous start and
#         this one, else EventLog 6006 (the event log stopped): a clean shutdown. EventLog 6008 or
#         Kernel-Power 41 just after the start: the shutdown before it was unexpected (power, crash).
# - by:   the newest User32 1074 before the start - the process, the user, the reason, the type and the
#         comment Windows recorded (Windows Update reads svchost.exe / TrustedInstaller.exe, SYSTEM).
# One row per start: metric_item restart:<up, UTC>, metric_unit event, status CRITICAL, the facts as
# key=value pairs; the collector stores an event once. A summary row says the last boot and the count.
# OS_RESTART_EVENTS names a JSON file that stands for the log, OS_RESTART_BOOT the last boot and OS_NOW
# the clock in the tests; nothing sets them on a host.
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
function Format-Utc($When) { return $When.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
# A value in a key=value message: no ';' (the pairs' separator), no line breaks.
function Clean($Text) { return ([string]$Text -replace '[;\r\n]+', ' ').Trim() }
try {
    $lookbackHours = Get-Setting 'OS_RESTART_LOOKBACK_HOURS' 24
    $nowText = [Environment]::GetEnvironmentVariable('OS_NOW')
    $now = if ($nowText) { ([DateTime]::Parse($nowText, [Globalization.CultureInfo]::InvariantCulture)).ToUniversalTime() } else { [DateTime]::UtcNow }
    $since = $now.AddHours(-$lookbackHours)
    $bootText = [Environment]::GetEnvironmentVariable('OS_RESTART_BOOT')
    $lastBoot = if ($bootText) { ([DateTime]::Parse($bootText, [Globalization.CultureInfo]::InvariantCulture)).ToUniversalTime() } else { (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime() }

    # The events, as plain records: time (UTC), id, provider, properties.
    $events = @()
    $unreadable = ''
    $fake = [Environment]::GetEnvironmentVariable('OS_RESTART_EVENTS')
    if ($fake) {
        foreach ($e in (Get-Content -Raw -Path $fake | ConvertFrom-Json)) {
            $events += [pscustomobject]@{ Time = ([DateTime]::Parse($e.time, [Globalization.CultureInfo]::InvariantCulture)).ToUniversalTime(); Id = [int]$e.id; Provider = [string]$e.provider; Props = @($e.properties | ForEach-Object { [string]$_ }) }
        }
    } else {
        try {
            # From a day before the window: the shutdown and its 1074 come before the first start in it.
            $filter = @{ LogName = 'System'; Id = @(12, 13, 41, 1074, 6005, 6006, 6008); StartTime = $since.AddHours(-24).ToLocalTime() }
            foreach ($e in (Get-WinEvent -FilterHashtable $filter -ErrorAction Stop)) {
                $events += [pscustomobject]@{ Time = $e.TimeCreated.ToUniversalTime(); Id = $e.Id; Provider = $e.ProviderName; Props = @($e.Properties | ForEach-Object { [string]$_.Value }) }
            }
        } catch {
            # "No events were found" is an empty log, not a failure.
            if ($_.Exception.Message -notmatch 'No events were found') { $unreadable = Clean $_.Exception.Message }
        }
    }
    $events = @($events | Sort-Object Time)
    $kernelStarts = @($events | Where-Object { $_.Id -eq 12 -and $_.Provider -eq 'Microsoft-Windows-Kernel-General' })
    $starts = if ($kernelStarts.Count) { $kernelStarts } else { @($events | Where-Object { $_.Id -eq 6005 -and $_.Provider -eq 'EventLog' }) }
    $boots = @($starts | ForEach-Object { $_.Time })
    # The current boot, if the log does not hold it (cleared, or unreadable). Kernel-General 12 is written
    # seconds after LastBootUpTime; two minutes apart is another boot - restarts can be minutes apart.
    # Not where the log's newest start has no stop after it: that start is this boot, and LastBootUpTime has moved with
    # the clock - it is the wall clock less the up time, and a clock set after a start made a restart that never was (2.11).
    $newest = if ($boots.Count) { @($boots | Sort-Object)[-1] } else { [DateTime]::MinValue }
    $ended = @($events | Where-Object { $_.Time -gt $newest -and (($_.Id -eq 13 -and $_.Provider -eq 'Microsoft-Windows-Kernel-General') -or ($_.Id -eq 6006 -and $_.Provider -eq 'EventLog')) })
    if ((-not $boots.Count -or $ended.Count) -and -not ($boots | Where-Object { [Math]::Abs(($_ - $lastBoot).TotalSeconds) -le 120 })) { $boots += $lastBoot }
    $boots = @($boots | Sort-Object)

    $rows = @()
    $count = 0
    for ($i = 0; $i -lt $boots.Count; $i++) {
        $up = $boots[$i]
        if ($up -lt $since -or $up -gt $now) { continue }
        $previous = if ($i -gt 0) { $boots[$i - 1] } else { [DateTime]::MinValue }
        $before = @($events | Where-Object { $_.Time -gt $previous -and $_.Time -le $up })
        $after = @($events | Where-Object { $_.Time -ge $up.AddMinutes(-1) -and $_.Time -le $up.AddMinutes(15) })
        $stop = @($before | Where-Object { $_.Id -eq 13 -and $_.Provider -eq 'Microsoft-Windows-Kernel-General' }) | Select-Object -Last 1
        if (-not $stop) { $stop = @($before | Where-Object { $_.Id -eq 6006 -and $_.Provider -eq 'EventLog' }) | Select-Object -Last 1 }
        $unexpected = @($after | Where-Object { ($_.Id -eq 6008 -and $_.Provider -eq 'EventLog') -or ($_.Id -eq 41 -and $_.Provider -eq 'Microsoft-Windows-Kernel-Power') }) | Select-Object -First 1
        $asked = @($before | Where-Object { $_.Id -eq 1074 -and $_.Provider -eq 'User32' }) | Select-Object -Last 1
        $pairs = @('kind=host')
        if ($stop) {
            $down = [int64]($up - $stop.Time).TotalSeconds
            $pairs += "down=$(Format-Utc $stop.Time)"
        } else {
            $down = ''
            $pairs += 'down=unknown'
        }
        $pairs += "up=$(Format-Utc $up)"
        if ($down -ne '') { $pairs += "down_seconds=$down" }
        if ($stop -and -not $unexpected) { $pairs += 'shutdown=clean' }
        elseif ($unexpected) {
            $pairs += 'shutdown=unexpected'
            if ($unexpected.Id -eq 6008 -and $unexpected.Props.Count -ge 2) { $pairs += "previous_shutdown=$(Clean ($unexpected.Props[0] + ' ' + $unexpected.Props[1]))" }
            else { $pairs += 'evidence=Kernel-Power 41 (rebooted without cleanly shutting down)' }
        }
        elseif ($unreadable) { $pairs += 'shutdown=unknown' }
        else { $pairs += 'shutdown=unknown (no shutdown event in the System log)' }
        if ($asked -and $asked.Props.Count -ge 7) {
            $pairs += "by=$(Clean $asked.Props[0])"
            $pairs += "user=$(Clean $asked.Props[6])"
            $pairs += "reason=$(Clean $asked.Props[2])"
            $pairs += "type=$(Clean $asked.Props[4])"
            if ((Clean $asked.Props[5]) -ne '') { $pairs += "comment=$(Clean $asked.Props[5])" }
            $pairs += "asked=$(Format-Utc $asked.Time)"
        } elseif ($unreadable) {
            $pairs += "by=not readable: $unreadable"
        } else {
            $pairs += 'by=not recorded (no event 1074 before it)'
        }
        $rows += New-MetricRow "restart:$(Format-Utc $up)" $down 'event' 'CRITICAL' ($pairs -join '; ')
        $count++
    }
    $uptime = [int64]($now - $lastBoot).TotalSeconds
    $summary = "last_boot=$(Format-Utc $lastBoot); uptime_seconds=$uptime; restarts=$count; lookback_hours=$lookbackHours"
    if ($unreadable) { $summary += "; events=not readable: $unreadable" }
    $rows = @(New-MetricRow 'boot' $uptime 'summary' 'OK' $summary) + $rows
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'boot' 'UNKNOWN' 'summary' 'UNKNOWN' (Clean $_.Exception.Message))) -Depth 4 -Compress
}
