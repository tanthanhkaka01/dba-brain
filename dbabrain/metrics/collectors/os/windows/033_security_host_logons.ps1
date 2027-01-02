$ErrorActionPreference = 'Stop'
# SECURITY_HOST_LOGONS (Windows): who failed to log on to this host and from where, and what in its logs somebody should be able to explain.
#
#   source:<address>            the failed logons (Security 4625) of the last HOST_LOGON_WINDOW_SECONDS (86400) from one address,
#                               the value their number; "this host" where the event names none. machine= what the machine that asked
#                               calls itself (2.11): with addresses by DHCP the name is what leads to it. by_hour= how many in each
#                               hour, UTC (<hour>x<times>): the reads overlap, and a page that adds them up counts each hour once
#   lockout:<account>           an account locked out (Security 4740) in the last HOST_EVENT_WINDOW_SECONDS (604800)
#   cleared:<log>:<time>        a log emptied (Security 1102, System 104)
#   service:<name>:<time>       a service installed (System 7045), its program without the arguments
#   audit:logon                 'off', only where the audit policy writes no failed logon down
#
# The name typed at a failed logon is stored only when the account exists: people type their password into that field, and an
# unknown name is counted, each once, and not shown. No argument of a service's command line either: it can hold a password.
#
# Always LOGGING: a stale service account fails for months. Reading the Security log takes an administrator or an Event Log Reader; without
# it the section is one row 'unreadable', and so it is on a host whose audit policy writes no failed logon down: its zero would say that nobody tried.
# At most HOST_LOGON_MAX_EVENTS (5000) events are read, the newest; past it the summary says cut=yes. Nothing is changed on the host.
function New-MetricRow($Item, $Value, $Unit, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = 'LOGGING'; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return $value }
    return $Default
}
function Get-Events($Filter, $Most) {
    # No event is no error here; every other failure is the caller's to say.
    try { return @(Get-WinEvent -FilterHashtable $Filter -MaxEvents $Most -ErrorAction Stop) }
    catch { if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') { return @() }; throw }
}
function Assert-Readable($Log) {
    # A login without the right is told 'no events were found', word for word as for a quiet log: it would read as nobody trying.
    [void][Diagnostics.Eventing.Reader.EventLogSession]::GlobalSession.GetLogInformation($Log, [Diagnostics.Eventing.Reader.PathType]::LogName).RecordCount
}
function Get-Utc($Time) { return $Time.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
function Get-Clean($Text) { return (([string]$Text) -replace '[|\r\n\t]', ' ').Trim() }
$reasons = @{ 'C000006A' = 'wrong password'; 'C0000064' = 'no such account'; 'C0000234' = 'account locked out'; 'C0000072' = 'account disabled'
              'C0000071' = 'password expired'; 'C0000193' = 'account expired'; 'C000015B' = 'logon type not granted'; 'C0000224' = 'password must change' }
$types = @{ 2 = 'console'; 3 = 'network'; 4 = 'batch'; 5 = 'service'; 7 = 'unlock'; 8 = 'network in the clear'; 10 = 'remote desktop'; 11 = 'cached' }
$now = Get-Date
$most = [int](Get-Setting 'HOST_LOGON_MAX_EVENTS' 5000)
$window = [int](Get-Setting 'HOST_LOGON_WINDOW_SECONDS' 86400)
$eventWindow = [int](Get-Setting 'HOST_EVENT_WINDOW_SECONDS' 604800)
$rows = @(); $total = 'not read'; $cut = 'no'; $covers = $window

try {
    Assert-Readable 'Security'
    $failed = @(Get-Events @{ LogName = 'Security'; Id = 4625; StartTime = $now.AddSeconds(-$window) } $most)
    $total = $failed.Count
    if ($total -ge $most) { $cut = 'yes' }
    # How much of the window the log still holds: a Security log of 20 MB is written over within hours on a busy host.
    $oldest = @(Get-WinEvent -LogName Security -Oldest -MaxEvents 1 -ErrorAction SilentlyContinue)
    if ($oldest.Count -gt 0) { $covers = [int][Math]::Min($window, ($now - $oldest[0].TimeCreated).TotalSeconds) }
    if ($cut -eq 'yes') { $covers = [int][Math]::Min($covers, ($now - $failed[-1].TimeCreated).TotalSeconds) }
    $sources = @{}
    foreach ($event in $failed) {
        $p = $event.Properties
        $address = [string]$p[19].Value
        if (-not $address -or $address -eq '-' -or $address -eq '127.0.0.1' -or $address -eq '::1') { $address = 'this host' }
        if (-not $sources.ContainsKey($address)) { $sources[$address] = @{ n = 0; why = @{}; how = @{}; who = @{}; machine = @{}; hour = @{}; guessed = @{}; first = $event.TimeCreated; last = $event.TimeCreated } }
        $one = $sources[$address]
        $code = '{0:X8}' -f $p[9].Value
        if ($code -eq '00000000') { $code = '{0:X8}' -f $p[7].Value }
        $why = if ($reasons.ContainsKey($code)) { $reasons[$code] } else { "0x$code" }
        $how = if ($types.ContainsKey([int]$p[10].Value)) { $types[[int]$p[10].Value] } else { 'type ' + $p[10].Value }
        $one.n++
        $hour = $event.TimeCreated.ToUniversalTime().ToString('yyyy-MM-ddTHH')
        $one.hour[$hour] = 1 + [int]$one.hour[$hour]
        $machine = Get-Clean $p[13].Value
        if ($machine -and $machine -ne '-') { $one.machine[$machine] = 1 + [int]$one.machine[$machine] }
        $one.why[$why] = 1 + [int]$one.why[$why]
        $one.how[$how] = 1 + [int]$one.how[$how]
        if ($code -eq 'C0000064' -or $why -like '0x*') { $one.guessed[([string]$p[6].Value + '\' + [string]$p[5].Value)] = 1 }
        else { $name = Get-Clean ([string]$p[6].Value + '\' + [string]$p[5].Value); $one.who[$name] = 1 + [int]$one.who[$name] }
        if ($event.TimeCreated -lt $one.first) { $one.first = $event.TimeCreated }
        if ($event.TimeCreated -gt $one.last) { $one.last = $event.TimeCreated }
    }
    $said = { param($Counts, $Take) (@($Counts.Keys | Sort-Object { -$Counts[$_] }, { $_ } | Select-Object -First $Take | ForEach-Object { "$_ ($($Counts[$_]))" }) -join '; ') }
    foreach ($address in ($sources.Keys | Sort-Object { -$sources[$_].n }, { $_ } | Select-Object -First 200)) {
        $one = $sources[$address]
        $rows += New-MetricRow "source:$address" $one.n 'attempts' ("kind=failed logon | source=$address | machine=" + (& $said $one.machine 4) + " | account=" + (& $said $one.who 5) + " | names_no_account_has=" + $one.guessed.Count +
            " | reason=" + (& $said $one.why 4) + " | way=" + (& $said $one.how 4) + " | first=" + (Get-Utc $one.first) + " | last=" + (Get-Utc $one.last) +
            " | by_hour=" + (@($one.hour.Keys | Sort-Object | ForEach-Object { "${_}x$($one.hour[$_])" }) -join ';'))
    }
    foreach ($event in (Get-Events @{ LogName = 'Security'; Id = 4740; StartTime = $now.AddSeconds(-$eventWindow) } 200)) {
        $name = Get-Clean $event.Properties[0].Value
        $rows += New-MetricRow ("lockout:$name" + ':' + (Get-Utc $event.TimeCreated)) 1 'event' ("kind=account locked out | source=" + (Get-Clean $event.Properties[1].Value) + " | account=$name | last=" + (Get-Utc $event.TimeCreated))
    }
    foreach ($event in (Get-Events @{ LogName = 'Security'; Id = 1102; StartTime = $now.AddSeconds(-$eventWindow) } 50)) {
        $rows += New-MetricRow ('cleared:Security:' + (Get-Utc $event.TimeCreated)) 1 'event' ("kind=log cleared | detail=the Security log was emptied | last=" + (Get-Utc $event.TimeCreated))
    }
}
catch {
    $rows += New-MetricRow 'source' 'unreadable' 'unreadable' ('the Security log is not read: ' + $_.Exception.Message)
}
try {
    Assert-Readable 'System'
    foreach ($event in (Get-Events @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Eventlog'; Id = 104; StartTime = $now.AddSeconds(-$eventWindow) } 50)) {
        $rows += New-MetricRow ('cleared:' + (Get-Clean $event.Properties[2].Value) + ':' + (Get-Utc $event.TimeCreated)) 1 'event' ("kind=log cleared | detail=the log " + (Get-Clean $event.Properties[2].Value) + " was emptied | last=" + (Get-Utc $event.TimeCreated))
    }
    foreach ($event in (Get-Events @{ LogName = 'System'; ProviderName = 'Service Control Manager'; Id = 7045; StartTime = $now.AddSeconds(-$eventWindow) } 200)) {
        $command = Get-Clean $event.Properties[1].Value
        if ($command -match '^"([^"]+)"') { $command = $Matches[1] } elseif ($command -match '^(.+?\.(?:exe|sys|dll))(?:\s|$)') { $command = $Matches[1] } else { $command = ($command -split '\s+')[0] }
        $name = Get-Clean $event.Properties[0].Value
        $rows += New-MetricRow ("service:$name" + ':' + (Get-Utc $event.TimeCreated)) 1 'event' ("kind=service installed | detail=$name, $command | last=" + (Get-Utc $event.TimeCreated))
    }
}
catch {
    $rows += New-MetricRow 'service' 'unreadable' 'unreadable' ('the System log is not read: ' + $_.Exception.Message)
}
$policy = 'not read'
try {
    # The subcategory by its id: its name is translated. The setting's own words are Windows', in its language.
    $line = @(& auditpol.exe /get '/subcategory:{0CCE9215-69AE-11D9-BED3-505054503030}' /r 2>$null | Where-Object { $_ -match '0CCE9215' })
    if ($line.Count -gt 0) { $policy = Get-Clean (($line[0] -split ',')[4]) }
}
catch { }
if ($total -is [int] -and $total -eq 0 -and $policy -ne 'not read' -and $policy -notmatch 'Failure') {
    # A quiet log and one nobody writes to look the same. Where Windows says it in another language, its own words are in the summary beside the zero.
    if ($policy -match 'No Auditing|^Success$') {
        $total = 'not audited'
        $rows += New-MetricRow 'source' 'unreadable' 'unreadable' ("this host writes no failed logon down (audit policy, Logon: $policy), so none can be counted")
        $rows += New-MetricRow 'audit:logon' 'off' 'setting' "kind=audit policy | detail=failed logons are written down nowhere on this host (Logon: $policy)"
    }
}
# A log nobody writes to, or that was not read, covers no hour: it is not told as a quiet one.
$told = if ($total -is [int]) { "covers_seconds=$covers | by_hour=yes | " } else { '' }
$rows += New-MetricRow 'logons' $total 'summary' ("failed_logons=$total | window_seconds=$window | ${told}cut=$cut | events_window_seconds=$eventWindow | logon_auditing=$policy | account=" + [Environment]::UserName)
ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
