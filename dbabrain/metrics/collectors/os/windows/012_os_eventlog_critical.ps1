$ErrorActionPreference = 'Stop'
# OS_EVENTLOG_CRITICAL (Windows): the System log's known signals by event id, and each log's count of
# Critical / Error events as context.
#
# Graded since 2.1.0 (audit 20261211 Windows gap 1 and (d) 7) - by id, not by count: a single NTFS 55
# was LOGGING while 20 harmless application errors warned, and storport 129 / 153 - logged at
# Warning level - were never read. One row per signal class over the last
# OS_EVENT_SIGNAL_WINDOW_SECONDS (3600, the interval: one storm is told in the hour it happens, not
# for 24 hourly runs), WARNING from one event, CRITICAL from OS_EVENT_SIGNAL_CRITICAL_COUNT (10):
# - signal:storage     disk 7 / 11 / 51 / 153 / 157, storport 129 / 153, iScsiPrt 9 / 39 / 129,
#                      the storage path timing out or failing before SQL Server's 833 (Microsoft:
#                      "Guidance for troubleshooting data corruption and disk errors");
# - signal:filesystem  Ntfs 50 / 55 / 98 / 140 - corruption that becomes 823 / 824: run chkdsk;
# - signal:hardware    WHEA-Logger: an Error or Critical one (uncorrected) is CRITICAL at once, a
#                      Warning one (corrected, logged past its threshold) WARNING;
# - signal:service_crash  Service Control Manager 7031 / 7034 (a service terminated unexpectedly):
#                      WARNING, CRITICAL when the service is a database's (its name holds one of
#                      OS_DB_SERVICE_WORDS: SQL Server, MSSQL, SQLAgent, Oracle, postgresql, MySQL).
# - signal:app_crash   Application log, Application Error 1000: a program ended on a fault, whoever started it.
#                      The Service Control Manager tells only of a service: ACME-192-0-2-102, 2026-12-20, a
#                      program run by a cluster agent crashed about once a minute for two days after a driver
#                      update, and every run read signal:service_crash 0 OK and the log's count LOGGING. The row names
#                      each program with the module it faulted in and the code. .NET Runtime 1026 is not
#                      read: it is the same crash written a second time.
# A damaged medium does not heal (2.5.0.2; ACME-192-0-2-53, 2026-12-18: 492 disk 7 "has a bad block" on
# Harddisk2 in a day, SQL Server's read of a backup on F: failing with OS error 23, and every hourly run OK
# because the storm was more than an hour old): a bad block (disk 7) and an NTFS structure found corrupt
# (Ntfs 55, 98 at Warning or worse) are LASTING - read again over OS_EVENT_LASTING_WINDOW_SECONDS (86400),
# asked by id so no other event crowds them out, and one is CRITICAL in every run while it is in that window.
# The per-log count (Level 1-2 over OS_EVENTLOG_HOURS, 24) is LOGGING, its top ids named.
# A storage signal names the disk the way Windows logged it (\Device\Harddisk2\DR2), which says nothing of F: -
# so its row names each such disk's lettered volumes, read from the host at run time (Win32_DiskDrive by its Index,
# its partitions, their logical disks): " disks: Harddisk2 = F:". Nothing about the host is in this file.
# OS_DISK_VOLUMES_FIXTURE names a JSON object {"<disk index>": ["F:", ...]} that stands for the host's disks in
# the tests (an index not in it is a disk the host does not list).
# OS_EVENT_FIXTURE names a JSON file of events (ProviderName, Id, Level, Message, AgeSeconds - how long ago,
# 0 when absent) that stands for the System log's signals in the tests; nothing sets it on a host.
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}

function Get-EventText($Event) {
    # The message and every insertion string: disk 7's device path is its first property, and a host whose
    # message DLL is missing has only the properties.
    return ([string]$Event.Message + ' ' + ((@($Event.Properties) | ForEach-Object { [string]$_.Value }) -join ' '))
}
function Get-DiskNote($Events) {
    <#
      " disks: Harddisk2 = F:; Harddisk3 = G: + H:" for every \Device\HarddiskN the events name - the
      Windows device naming, not a host's - or '' when they name none. Never silent about a read that failed.
      No comma in it: a metric message is comma-separated key=value pairs.
    #>
    $indexes = @($Events | ForEach-Object { [regex]::Matches((Get-EventText $_), '\\Device\\Harddisk(\d+)\\') } |
        ForEach-Object { [int]$_.Groups[1].Value } | Sort-Object -Unique)
    if ($indexes.Count -eq 0) { return '' }
    try {
        $volumes = @{}
        $fixture = [Environment]::GetEnvironmentVariable('OS_DISK_VOLUMES_FIXTURE')
        if ($fixture) {
            $read = Get-Content -Raw -Path $fixture | ConvertFrom-Json
            foreach ($name in $read.PSObject.Properties.Name) { $volumes[[int]$name] = @($read.$name | ForEach-Object { [string]$_ }) }
        }
        else {
            foreach ($drive in @(Get-CimInstance Win32_DiskDrive)) {
                $volumes[[int]$drive.Index] = @(Get-CimAssociatedInstance -InputObject $drive -ResultClassName Win32_DiskPartition |
                    ForEach-Object { Get-CimAssociatedInstance -InputObject $_ -ResultClassName Win32_LogicalDisk } |
                    ForEach-Object { [string]$_.DeviceID } | Sort-Object -Unique)
            }
        }
        $named = foreach ($index in $indexes) {
            if (-not $volumes.ContainsKey($index)) { "Harddisk$index = not on this host now" }
            elseif ($volumes[$index].Count -eq 0) { "Harddisk$index = no lettered volume" }
            else { "Harddisk$index = " + ($volumes[$index] -join ' + ') }
        }
        return ' disks: ' + ($named -join '; ')
    }
    catch {
        return ' disks: not read - ' + (($_.Exception.Message -replace '\s+', ' ') -replace ',', ';')
    }
}

function Get-CrashName($Event) {
    # "app.exe in module.dll c0000409" from an Application Error 1000's insertion strings (0 the program, 3 the
    # module, 6 the code): the message is in the host's language, the strings are not. No comma in it.
    $values = @(@($Event.Properties) | ForEach-Object { [string]$_.Value })
    if ($values.Count -lt 7 -or -not $values[0]) { return 'program not named' }
    return (($values[0] + ' in ' + $values[3] + ' ' + $values[6]) -replace '\s+', ' ') -replace ',', ';'
}

function Get-EventExcerpt($Event) {
    <#
      A short piece of what the event actually SAYS, so an alert names the fault instead of only
      counting it.

      `.Message` is empty for a classic event source whose message-resource DLL is not registered
      on the host - Event Viewer shows "The description for Event ID N cannot be found", and so did
      we. `Dynamics Server Azure` (the Dynamics AX AOS) is one: 26,000 error events on
      192.0.2.116-119 in 24h and the alert could say nothing about any of them. The text is
      still there, in EventData, which is what the fallback reads.

      Longest property under the cap, not the first: those events carry
      P0="Object Server Azure:" (a label), P1=the ODBC error, P2=the entire failing SQL statement
      (~10 KB), P3=the session. The error is the longest field that is still a sentence, and the
      cap is what keeps P2 out - one metric row must never carry a 10 KB query.

      Commas are stripped because a metric message is `key=value` pairs separated by commas
      (dbabrain.common.interval_rates.message_fields); free text with commas in it invents fields.
    #>
    $text = [string]$Event.Message
    if (-not $text) {
        $candidates = @($Event.Properties |
            ForEach-Object { [string]$_.Value } |
            Where-Object { $_ -and $_.Trim().Length -ge 10 -and $_.Length -le 400 })
        if ($candidates.Count -gt 0) {
            $text = ($candidates | Sort-Object { $_.Length } -Descending | Select-Object -First 1)
        }
    }
    if (-not $text) { return 'none' }
    $text = ($text -replace '\s+', ' ') -replace ',', ';'
    $text = $text.Trim()
    if ($text.Length -gt 180) { $text = $text.Substring(0, 180) + '...' }
    return $text
}
try {
    $hours = 24
    if ($env:OS_EVENTLOG_HOURS) { $hours = [int]$env:OS_EVENTLOG_HOURS }
    # How many events to pull back per log. Everything below is derived from three facts - the
    # count, the newest timestamp, and the top 3 event ids - so reading the whole window was only
    # ever a way of getting them, never something the metric needed.
    #
    # Unbounded, it could not survive the case it exists for. On 2026-08-09 the four AX servers
    # 192.0.2.116-119 logged ~26,000 `Dynamics Server Azure` event 117 records in 24 hours;
    # `@(Get-WinEvent ...)` materialised all of them, `Group-Object` and `Sort-Object` walked them,
    # and the whole thing had to finish inside this metric's 60s timeout. It did not: 22 consecutive
    # `WinRM command timed out after 60 seconds` per host, and the event log metric went blind
    # precisely while the event log was screaming. It recovered only when the storm aged out of the
    # window.
    $maxEvents = 500
    if ($env:OS_EVENTLOG_MAX_EVENTS) { $maxEvents = [int]$env:OS_EVENTLOG_MAX_EVENTS }
    $logs = @('System', 'Application')
    if ($env:OS_EVENTLOG_NAMES) {
        $logs = @($env:OS_EVENTLOG_NAMES -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    }
    $since = (Get-Date).AddHours(-1 * $hours)
    $rows = @()

    $signalWindow = [int](Get-Setting 'OS_EVENT_SIGNAL_WINDOW_SECONDS' 3600)
    $criticalCount = [int](Get-Setting 'OS_EVENT_SIGNAL_CRITICAL_COUNT' 10)
    $lastingWindow = [int](Get-Setting 'OS_EVENT_LASTING_WINDOW_SECONDS' 86400)
    $dbWords = @('SQL Server', 'MSSQL', 'SQLAgent', 'Oracle', 'postgresql', 'MySQL')
    if ($env:OS_DB_SERVICE_WORDS) { $dbWords = @($env:OS_DB_SERVICE_WORDS -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
    # Provider -> ids. The provider is matched on its name's end: disk events come from "disk",
    # storport's from "storport" or "Microsoft-Windows-StorPort" depending on the build.
    $classes = [ordered]@{
        storage = @{ disk = @(7, 11, 51, 153, 157); storport = @(129, 153); iscsiprt = @(9, 39, 129) }
        filesystem = @{ ntfs = @(50, 55, 98, 140) }
        hardware = @{ 'whea-logger' = @() }
        service_crash = @{ 'service control manager' = @(7031, 7034) }
        app_crash = @{ 'application error' = @(1000) }
    }
    # What stays broken once logged: a subset of the classes above, read over the lasting window.
    $lasting = [ordered]@{
        storage = @{ disk = @(7) }
        filesystem = @{ ntfs = @(55, 98) }
    }
    $lastingAdvice = @{
        storage = 'the disk holds bad blocks and a damaged medium does not heal - move the data off it (SQL Server: DBCC CHECKDB the databases on it) and have the disk replaced'
        filesystem = 'NTFS found its own structure corrupt and it stays so until chkdsk repairs it - plan chkdsk; OS_FILESYSTEM_HEALTH says whether the dirty bit is set'
    }
    $advice = @{
        storage = 'the storage path is timing out or failing - read the disk, HBA, multipath or the hypervisor datastore before SQL Server reports 833 / 823'
        filesystem = 'NTFS met corruption - plan chkdsk; OS_FILESYSTEM_HEALTH says whether the dirty bit is set'
        hardware = 'the hardware reported an error (WHEA) - tell whoever owns the host; uncorrected ones end in a bug check'
        service_crash = 'a service terminated unexpectedly - the event names it; SQL Server''s own error log says why'
        app_crash = 'a program ended on a fault - when it keeps crashing read what changed on the host just before the first one (an update; a driver; a new build)'
    }
    $fixture = [Environment]::GetEnvironmentVariable('OS_EVENT_FIXTURE')
    $now = Get-Date
    $signalSince = $now.AddSeconds(-1 * $signalWindow)
    $lastingSince = $now.AddSeconds(-1 * $lastingWindow)
    try {
        $lastingSignals = @()
        # Parenthesised: Windows PowerShell's ConvertFrom-Json hands an array on as one object.
        if ($fixture) {
            $all = @((Get-Content -Raw -Path $fixture | ConvertFrom-Json) | ForEach-Object {
                $age = if ($null -ne $_.AgeSeconds) { [double]$_.AgeSeconds } else { 0 }
                $_ | Add-Member -NotePropertyName TimeCreated -NotePropertyValue $now.AddSeconds(-1 * $age) -Force -PassThru })
            $signals = @($all | Where-Object { $_.TimeCreated -ge $signalSince })
            $lastingSignals = @($all | Where-Object { $_.TimeCreated -ge $lastingSince })
        }
        else {
            # Asked by id, at every level: storport 129 and disk 153 are Warnings. WHEA by its provider
            # (an unregistered provider - Windows before 2008 - answers nothing).
            $ids = @()
            foreach ($class in $classes.Keys) {
                if ($class -eq 'app_crash') { continue }
                foreach ($name in $classes[$class].Keys) { $ids += $classes[$class][$name] }
            }
            $ids = @($ids | Sort-Object -Unique)
            $signals = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = $ids; StartTime = $signalSince } -MaxEvents $maxEvents -ErrorAction SilentlyContinue)
            $signals += @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WHEA-Logger'; StartTime = $signalSince } -MaxEvents $maxEvents -ErrorAction SilentlyContinue)
            $signals += @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'Application Error'; Id = 1000; StartTime = $signalSince } -MaxEvents $maxEvents -ErrorAction SilentlyContinue)
            $lastingIds = @()
            foreach ($class in $lasting.Keys) { foreach ($name in $lasting[$class].Keys) { $lastingIds += $lasting[$class][$name] } }
            $lastingSignals = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = @($lastingIds | Sort-Object -Unique); StartTime = $lastingSince } -MaxEvents $maxEvents -ErrorAction SilentlyContinue)
        }
        foreach ($class in $classes.Keys) {
            $hits = @()
            foreach ($entry in $signals) {
                # Information is no signal: Ntfs 98 is also the "volume is healthy" line at Level 4.
                $level = [int]$entry.Level
                if ($level -eq 0 -or $level -ge 4) { continue }
                $provider = ([string]$entry.ProviderName).ToLower()
                foreach ($name in $classes[$class].Keys) {
                    $classIds = $classes[$class][$name]
                    if (($provider -eq $name -or $provider.EndsWith('-' + $name)) -and ($classIds.Count -eq 0 -or $classIds -contains [int]$entry.Id)) { $hits += $entry }
                }
            }
            $count = $hits.Count
            $status = if ($count -ge $criticalCount) { 'CRITICAL' } elseif ($count -gt 0) { 'WARNING' } else { 'OK' }
            $why = ''
            # The lasting ones over their own window; those older than the hour are added to the count.
            $kept = @()
            if ($lasting.Contains($class)) {
                foreach ($entry in $lastingSignals) {
                    $level = [int]$entry.Level
                    if ($level -eq 0 -or $level -ge 4) { continue }
                    $provider = ([string]$entry.ProviderName).ToLower()
                    foreach ($name in $lasting[$class].Keys) {
                        if (($provider -eq $name -or $provider.EndsWith('-' + $name)) -and $lasting[$class][$name] -contains [int]$entry.Id) { $kept += $entry }
                    }
                }
            }
            $older = @($kept | Where-Object { $_.TimeCreated -lt $signalSince })
            # Which volumes the disks these events name hold - said once, after the first excerpt the row prints.
            $diskNote = if ($class -eq 'storage') { Get-DiskNote (@($hits) + @($kept)) } else { '' }
            $lastingNote = ''
            if ($kept.Count -gt 0) {
                $status = 'CRITICAL'
                $newest = @($kept | Sort-Object TimeCreated -Descending)[0]
                $keptIds = ($kept | Group-Object { "$($_.ProviderName)/$($_.Id)" } | Sort-Object Count -Descending |
                    ForEach-Object { "$($_.Name) x$($_.Count)" }) -join '; '
                # A capped read is not the window: it says how far back the events it did read go.
                $floor = if ($lastingSignals.Count -ge $maxEvents) {
                    $oldest = @($lastingSignals | Sort-Object TimeCreated)[0]
                    ' (at least: the newest ' + $maxEvents + ' read, back to ' + $oldest.TimeCreated.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') + ')'
                } else { '' }
                $lastingNote = (" Lasting: $($kept.Count) event(s)$floor in the last $($lastingWindow)s, ids=$keptIds, newest_at=" +
                    $newest.TimeCreated.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') + ' ' + (Get-EventExcerpt $newest) +
                    $(if ($hits.Count -eq 0) { $diskNote } else { '' }) +
                    ' - CRITICAL while one is in that window. Next: ' + $lastingAdvice[$class] + '.')
            }
            $count += $older.Count
            if ($class -eq 'hardware' -and @($hits | Where-Object { [int]$_.Level -le 2 }).Count -gt 0) {
                $status = 'CRITICAL'; $why = ' An uncorrected hardware error (WHEA Error / Critical) is CRITICAL at once.'
            }
            if ($class -eq 'service_crash') {
                $database = @($hits | Where-Object { $text = [string]$_.Message; @($dbWords | Where-Object { $text -like "*$_*" }).Count -gt 0 })
                if ($database.Count -gt 0) { $status = 'CRITICAL'; $why = " A database service is among them ($($dbWords -join ' / '))." }
            }
            $source = if ($class -eq 'app_crash') { 'Application' } else { 'System' }
            if ($count -eq 0) {
                $rows += New-MetricRow "signal:$class" 0 'events' 'OK' "No $class signal in the $source log over the last $($signalWindow)s."
            }
            elseif ($hits.Count -eq 0) {
                $rows += New-MetricRow "signal:$class" $count 'events' $status (
                    "0 event(s) in the last $($signalWindow)s." + $lastingNote)
            }
            else {
                $named = ($hits | Group-Object { "$($_.ProviderName)/$($_.Id)" } | Sort-Object Count -Descending |
                    ForEach-Object { "$($_.Name) x$($_.Count)" }) -join '; '
                if ($class -eq 'app_crash') {
                    # The five that crashed most: the row is read in a message, not a list of a whole host.
                    $named += ', crashed=' + (($hits | Group-Object { Get-CrashName $_ } | Sort-Object Count -Descending |
                        Select-Object -First 5 | ForEach-Object { "$($_.Name) x$($_.Count)" }) -join '; ')
                }
                $rows += New-MetricRow "signal:$class" $count 'events' $status (
                    "$($hits.Count) event(s) in the last $($signalWindow)s, critical_from=$criticalCount, ids=$named, newest=" +
                    (Get-EventExcerpt $hits[0]) + "$diskNote.$why Next: $($advice[$class])." + $lastingNote)
            }
        }
    }
    catch {
        $rows += New-MetricRow 'signal:storage' 'n/a' 'events' 'LOGGING' ("not read: the event logs' signals could not be read here. " + $_.Exception.Message)
    }
    foreach ($log in $logs) {
        # Level 1 = Critical, 2 = Error. Warnings are deliberately out of scope.
        # -MaxEvents returns the NEWEST first, so a truncated read still carries the most recent
        # events - the ones an operator is looking at - rather than an arbitrary slice.
        if ($fixture) { $events = @() }
        else { $events = @(Get-WinEvent -FilterHashtable @{ LogName = $log; Level = 1, 2; StartTime = $since } -MaxEvents $maxEvents -ErrorAction SilentlyContinue) }
        $count = $events.Count
        $truncated = $count -ge $maxEvents
        # Context, not a finding (2.1.0): the signal rows above grade by id.
        $status = if ($count -eq 0) { 'OK' } else { 'LOGGING' }
        if ($count -eq 0) {
            $rows += New-MetricRow $log '0' 'events' 'OK' "No critical or error events in $log over the last $hours hours."
        }
        else {
            $top = $events | Group-Object Id | Sort-Object Count -Descending | Select-Object -First 3
            $detail = ($top | ForEach-Object {
                $sample = $_.Group[0]
                "event_id=" + $_.Name + " count=" + $_.Count + " source=" + $sample.ProviderName +
                    " text=" + (Get-EventExcerpt $sample)
            }) -join '; '
            $latest = $events[0].TimeCreated.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
            # `metric_value` stays a plain number, because that is what the chart and any
            # `warning_threshold` override parse - ">=500" would be dropped by both. The truncation
            # is announced beside it instead, the same split `execute_cursor_batches` uses for a
            # capped result set: the value is usable, and "500" is never mistaken for the whole
            # window because `truncated=yes` says otherwise in the message the reports quote.
            # It also warns that `top=` ranks the newest $maxEvents rather than the window.
            $note = if ($truncated) { ", truncated=yes, cap=$maxEvents, count_is_a_floor=yes (top ranks the newest $maxEvents only)" } else { ", truncated=no" }
            $rows += New-MetricRow $log $count 'events' $status "window_hours=$hours, latest=$latest, top=$detail$note"
        }
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'eventlog' 'UNKNOWN' 'events' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
