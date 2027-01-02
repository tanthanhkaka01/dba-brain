$ErrorActionPreference = 'Stop'
# OS_TIME_SYNC (Windows): the time source w32tm reports - a failure or a free-running clock WARNING.
# Since 2.1.0, from the same /query /status answer:
# - last_sync_age: hours since "Last Successful Sync Time", WARNING above OS_TIME_SYNC_MAX_AGE_HOURS
#   (24) - a source configured but not answering keeps its name for days while the clock drifts;
#   a time w32tm does not give (unspecified, a free-running clock) is not graded;
# - stratum in the time_sync row's message;
# - time_service_events: Microsoft-Windows-Time-Service warnings and errors in the System log over
#   OS_TIME_EVENT_WINDOW_SECONDS (3600), LOGGING with their ids (not graded: the age row is the finding).
# The offset itself is OS_CLOCK's, read against the reference time.
# OS_W32TM_OUTPUT (a file holding w32tm's answer) and OS_TIME_EVENTS (a count) stand for the host in
# the tests; nothing sets them on a host.
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
try {
    # Resolve w32tm by absolute path instead of relying on PATH: some remoting/SSH shells run
    # with a stripped environment (no PATH to System32, and even $env:SystemRoot empty), so a
    # bare 'w32tm' is "not recognized" and Join-Path on an empty env var fails. Use the .NET
    # OS API [Environment]::SystemDirectory (never empty) as the primary source, with a
    # hard-coded fallback and Sysnative for a 32-bit host process.
    $sysDir = [Environment]::SystemDirectory
    if (-not $sysDir) { $sysDir = 'C:\Windows\System32' }
    $w32tm = Join-Path $sysDir 'w32tm.exe'
    if (-not (Test-Path $w32tm -ErrorAction SilentlyContinue)) {
        $alt = 'C:\Windows\Sysnative\w32tm.exe'
        if (Test-Path $alt -ErrorAction SilentlyContinue) { $w32tm = $alt } else { $w32tm = 'w32tm' }
    }
    $fixture = [Environment]::GetEnvironmentVariable('OS_W32TM_OUTPUT')
    if ($fixture) { $output = @(Get-Content -Path $fixture); $exit = 0 }
    else {
        $output = & $w32tm /query /status 2>&1
        $exit = $LASTEXITCODE
    }
    $status = if ($exit -eq 0) { 'OK' } else { 'WARNING' }
    # Take the FIRST match and force it to a string before trimming.
    #
    # On one Windows host this metric failed every two hours with "Method invocation failed because
    # [System.Object[]] does not contain a method named 'Trim'". The old expression trimmed
    # whatever Where-Object returned, and that is an array as soon as more than one line matches
    # — and `$output` here is a *mixed* Object[] because `2>&1` merges stderr in as ErrorRecord
    # objects, not strings. The precise shape that host produced was not reproducible from here,
    # so this does not try to handle one case: it removes the assumption entirely. Exactly one
    # element, coerced to string, then trimmed — no array can reach .Trim() whatever w32tm emits.
    $sourceLine = @($output | Where-Object { $_ -match '^Source:' } | Select-Object -First 1)
    $source = ([string]($sourceLine -join '')) -replace '^Source:\s*', ''
    $source = $source.Trim()
    if (-not $source) { $source = 'UNKNOWN' }
    # A host on its own hardware clock answers w32tm with exit 0 and a source, so the exit alone
    # graded it OK - yet nothing is keeping its time (2.1.0: a host whose time service is not
    # synchronised is WARNING while its offset is still small - that is how a drift starts). The
    # hypervisor's provider (VM IC Time Synchronization Provider, common on virtual machines) IS a
    # source: whether its time is right is INSTANCE_CLOCK's offset to say, not this.
    $freeRunning = $source -match 'Local CMOS Clock|Free-running System Clock'
    if ($exit -eq 0 -and $freeRunning) { $status = 'WARNING' }
    # When w32tm fails there is no status block to parse, and reporting a bare
    # "time source is UNKNOWN" throws away the one thing that explains why — the tool's own
    # error text, which is already in $output because of the 2>&1 merge. Without it this metric
    # says "something is wrong with time sync" and leaves the operator to go and run w32tm by
    # hand to find out that, say, the service is stopped or the binary is not on PATH in a
    # WinRM session.
    if ($exit -ne 0 -or $source -eq 'UNKNOWN') {
        $detail = (($output | ForEach-Object { [string]$_ }) -join ' ').Trim()
        if ($detail.Length -gt 400) { $detail = $detail.Substring(0, 400) }
        if (-not $detail) { $detail = "w32tm produced no output (exit $exit)." }
        $message = "Windows time source is $source. w32tm exit=$exit; output: $detail"
    }
    elseif ($freeRunning) {
        $message = "Windows time source is $source - no time server keeps this clock, only its own hardware; point it at the domain hierarchy (w32tm /config /syncfromflags:domhier /update)."
    }
    else {
        $message = "Windows time source is $source."
    }
    $stratumLine = [string](@($output | Where-Object { $_ -match '^Stratum:' } | Select-Object -First 1) -join '')
    $stratum = ($stratumLine -replace '^Stratum:\s*', '').Trim()
    if ($stratum) { $message = "$message stratum=$($stratum -replace ',', ';')" }
    $rows = @(New-MetricRow 'time_sync' $source 'status' $status $message)

    $maxAge = Get-Setting 'OS_TIME_SYNC_MAX_AGE_HOURS' 24
    $syncLine = [string](@($output | Where-Object { $_ -match '^Last Successful Sync Time:' } | Select-Object -First 1) -join '')
    $syncText = ($syncLine -replace '^Last Successful Sync Time:\s*', '').Trim()
    if ($exit -eq 0 -and $syncText -and -not $freeRunning) {
        $parsed = [datetime]::MinValue
        # w32tm writes the time in the host's own culture and zone, which is what Parse reads it in.
        if ([datetime]::TryParse($syncText, [ref]$parsed)) {
            $ageHours = [math]::Round(((Get-Date) - $parsed).TotalHours, 2)
            $ageStatus = if ($ageHours -gt $maxAge) { 'WARNING' } else { 'OK' }
            $rows += New-MetricRow 'last_sync_age' $ageHours 'hours' $ageStatus (
                "last_successful_sync=$($syncText -replace ',', ';'), age_hours=$ageHours, warn_above_hours=$maxAge, source=$source")
        }
        else {
            $rows += New-MetricRow 'last_sync_age' 'n/a' 'hours' 'LOGGING' "not read: w32tm gave the last sync as '$($syncText -replace ',', ';')', which is not a time"
        }
    }

    $window = [int](Get-Setting 'OS_TIME_EVENT_WINDOW_SECONDS' 3600)
    try {
        $override = [Environment]::GetEnvironmentVariable('OS_TIME_EVENTS')
        if ($override) { $events = @(1..[int]$override | ForEach-Object { New-Object PSObject -Property @{ Id = 36 } }) }
        elseif ($fixture) { $events = @() }
        else {
            $events = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Time-Service'; Level = 2, 3; StartTime = (Get-Date).AddSeconds(-$window) } -MaxEvents 100 -ErrorAction SilentlyContinue)
        }
        $ids = ($events | Group-Object Id | ForEach-Object { "$($_.Name) x$($_.Count)" }) -join '; '
        $eventStatus = if ($events.Count -gt 0) { 'LOGGING' } else { 'OK' }
        $rows += New-MetricRow 'time_service_events' $events.Count 'events' $eventStatus (
            "time_service_events=$($events.Count) in the last $($window)s$(if ($ids) { ", ids=$ids" }) (Time-Service warnings and errors; not graded)")
    }
    catch {
        $rows += New-MetricRow 'time_service_events' 'n/a' 'events' 'LOGGING' ("not read: the System log cannot be read here. " + $_.Exception.Message)
    }

    # clock_steps: how far, how often and when this clock was set in the last OS_CLOCK_STEP_WINDOW_SECONDS (86400): Kernel-General 1, which holds the
    # new time and the old. Every synchronisation writes one, so only a step of OS_CLOCK_STEP_LEAST_SECONDS (1) or more counts. A clock that is set
    # back once a day is right again minutes later, and a read each hour misses it (2.11). Not graded: OS_CLOCK grades the clock itself.
    $stepWindow = [int](Get-Setting 'OS_CLOCK_STEP_WINDOW_SECONDS' 86400); $least = [double](Get-Setting 'OS_CLOCK_STEP_LEAST_SECONDS' 1)
    try {
        $given = [Environment]::GetEnvironmentVariable('OS_CLOCK_SET')      # "<new>/<old>;<new>/<old>" in the tests
        $set = @()
        if ($null -ne $given) { $set = @($given -split ';' | Where-Object { $_ } | ForEach-Object { $two = $_ -split '/'; ,@(([datetime]$two[0]).ToUniversalTime(), ([datetime]$two[1]).ToUniversalTime()) }) }
        elseif (-not $fixture) {
            $set = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Kernel-General'; Id = 1; StartTime = (Get-Date).AddSeconds(-$stepWindow) } -MaxEvents 5000 -ErrorAction SilentlyContinue |
                ForEach-Object { ,@($_.Properties[0].Value, $_.Properties[1].Value) } | Where-Object { $_[0] -is [datetime] -and $_[1] -is [datetime] })
        }
        $worst = 0.0; $when = 'none'; $steps = 0
        foreach ($one in $set) {
            $by = ($one[0] - $one[1]).TotalSeconds
            if ([math]::Abs($by) -lt $least) { continue }
            $steps++
            if ([math]::Abs($by) -gt [math]::Abs($worst)) { $worst = $by; $when = $one[1].ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
        }
        $rows += New-MetricRow 'clock_steps' ([math]::Round($worst, 3)) 'seconds' $(if ($steps) { 'LOGGING' } else { 'OK' }) (
            "clock_steps=$steps, jumps=0, largest_seconds=$([math]::Round($worst, 3)), at=$when, window_seconds=$stepWindow, from=the System log (not graded: OS_CLOCK grades the clock)")
    }
    catch {
        $rows += New-MetricRow 'clock_steps' 'not read' 'unreadable' 'LOGGING' ('the System log cannot be read here: ' + $_.Exception.Message)
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'time_sync' 'UNKNOWN' 'status' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
