$ErrorActionPreference = 'Stop'
# SECURITY_HOST_THREATS (Windows): what this host's own antivirus found on it, and what became of it.
#
#   threat:<name>#<found, UTC>   one finding of Microsoft Defender's history; the value is what became of it
#   scanner:<service>            another product that guards this host: its findings are not read here, and that is said
#   scanner:none                 nothing on this host looks for malware
#   threats                      how many findings, how many still stand, and what was asked
#
# The lists beside this one say what a host is like; this one says that something was found on it. Graded - ERROR: a finding that still stands
# (Defender only saw it, what it tried failed, or the threat is active now). WARNING: one that was dealt with - quarantined, removed, cleaned,
# blocked - and found less than HOST_THREAT_RECENT_SECONDS (86400) ago: it is gone, and how it came here is still to be asked. Older ones, and
# what a person allowed, are LOGGING.
#
# Read from Defender's own history (Get-MpThreatDetection), HOST_THREAT_DAYS (30) back. Defender writes states its own class does not name
# (7 and 8 were seen on Windows 11, on files it had stopped or quarantined): such a finding is asked of the file itself. Still there, or what
# Defender did failed, and it stands; gone, and it was dealt with. The findings of another product (the services HOST_AV_SERVICES names, as
# os/windows/035) are not read: its row says so, never "none". A file is named by its path and nothing of it is opened; a command line is
# never kept, it can hold a password.
function New-MetricRow($Item, $Value, $Unit, $Message, $Status = 'LOGGING') {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = $Status; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return $value }
    return $Default
}
function Get-Clean($Text) { return (([string]$Text) -replace '[|\r\n\t]', ' ').Trim() }
function Get-Said($Time) { if ($Time) { return ([DateTime]$Time).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }; return 'not known' }
function Get-Became($Id) {
    # What Defender says became of a finding (ThreatStatusID), and whether it still stands: $null for a state its class does not name.
    switch ([int]$Id) {
        1 { return @('found, nothing done', $true) }
        2 { return @('cleaned', $false) }
        3 { return @('quarantined', $false) }
        4 { return @('removed', $false) }
        5 { return @('allowed', $false) }
        6 { return @('blocked', $false) }
        102 { return @('quarantine failed', $true) }
        103 { return @('removal failed', $true) }
        104 { return @('allowing failed', $true) }
        105 { return @('abandoned', $true) }
        107 { return @('blocking failed', $true) }
        default { return @("state $([int]$Id)", $null) }
    }
}
function Get-Place($Resource) {
    # What a finding names: @(kind, what is shown of it, the file's path where it is one). A command line is told by its program alone.
    $text = [string]$Resource
    if ($text -notmatch '(?s)^([A-Za-z]+):_?(.*)$') { return @('other', 'not a place Defender names by kind', $null) }
    $kind = $Matches[1].ToLower(); $rest = [string]$Matches[2]
    if ($kind -eq 'file' -or $kind -eq 'containerfile') { return @($kind, (Get-Clean $rest), ($rest -split '->')[0]) }
    if ($kind -eq 'cmdline' -or $kind -eq 'amsi') {
        $program = if ($rest -match '^"([^"]+)"') { $Matches[1] } elseif ($rest -match '^(.+?\.(exe|com|bat|cmd))(\s|$)') { $Matches[1] } else { ($rest -split '\s+')[0] }
        return @($kind, ('a command of ' + (Get-Clean $program) + ', not kept'), $null)
    }
    if ($kind -eq 'webfile') { return @($kind, (Get-Clean (($rest -split '[|?]')[0])), $null) }
    $shown = Get-Clean $rest
    return @($kind, ("${kind}: " + $shown.Substring(0, [Math]::Min(160, $shown.Length))), $null)
}
function Get-Grade($Stands, $Became, $Age, $Recent) {
    if ($Stands) { return 'ERROR' }
    if ($Became -eq 'allowed') { return 'LOGGING' }
    if ($Age -ge 0 -and $Age -lt $Recent) { return 'WARNING' }
    return 'LOGGING'
}
$rows = @(); $days = [int](Get-Setting 'HOST_THREAT_DAYS' 30); $recent = [int](Get-Setting 'HOST_THREAT_RECENT_SECONDS' 86400)
$now = (Get-Date).ToUniversalTime(); $count = 0; $standing = 0; $fresh = 0; $read = 'nothing'; $others = @(); $seen = @{}
$services = @{}; foreach ($service in (Get-Service)) { $services[$service.Name] = [string]$service.Status }
if ($services.ContainsKey('WinDefend') -and (Get-Command Get-MpThreatDetection -ErrorAction SilentlyContinue)) {
    try {
        $names = @{}; $active = @{}; $grave = @{}
        $words = @{ '1' = 'low'; '2' = 'moderate'; '4' = 'high'; '5' = 'severe' }
        foreach ($threat in @(Get-MpThreat -ErrorAction Stop)) {
            $id = [string]$threat.ThreatID
            $names[$id] = Get-Clean $threat.ThreatName; $active[$id] = [bool]$threat.IsActive
            $grave[$id] = if ($words.ContainsKey([string]$threat.SeverityID)) { $words[[string]$threat.SeverityID] } else { 'not said' }
        }
        $ran = @{ '1' = 'blocked before it ran'; '2' = 'allowed to run'; '3' = 'running'; '4' = 'not running' }
        foreach ($found in @(Get-MpThreatDetection -ErrorAction Stop | Sort-Object InitialDetectionTime -Descending)) {
            $at = ([DateTime]$found.InitialDetectionTime).ToUniversalTime()
            $age = [int64]($now - $at).TotalSeconds
            if ($age -gt ($days * 86400)) { continue }
            $id = [string]$found.ThreatID
            $name = if ($names.ContainsKey($id) -and $names[$id]) { $names[$id] } else { "threat $id" }
            $became = Get-Became $found.ThreatStatusID
            $places = @($found.Resources | Where-Object { $_ } | ForEach-Object { , (Get-Place $_) })
            $files = @($places | Where-Object { $_[2] } | ForEach-Object { $_[2] })
            $there = if (-not $files.Count) { 'not asked' } elseif (@($files | Where-Object { Test-Path -LiteralPath $_ }).Count) { 'yes' } else { 'no' }
            $word = $became[0]
            if ($null -eq $became[1]) {
                # A state the class does not name: asked of the file, and of whether Defender says its action went through.
                $stands = ($there -eq 'yes') -or (-not [bool]$found.ActionSuccess)
                $word += $(if ($there -eq 'yes') { ', the file is still there' } elseif ($there -eq 'no') { ', the file is gone' } elseif ($found.ActionSuccess) { ', what Defender did went through' } else { ', what Defender did failed' })
            }
            else { $stands = [bool]$became[1] }
            $stands = $stands -or [bool]$active[$id]
            $status = Get-Grade $stands $became[0] $age $recent
            $count++
            if ($stands) { $standing++ } elseif ($status -eq 'WARNING') { $fresh++ }
            $detail = if ($stands) { 'it is still on this host: look at it there, and take the host off the network if it ran' }
                      elseif ($became[0] -eq 'allowed') { 'a person told Defender to leave it' }
                      else { 'Defender dealt with it; how it came here, and whether it ran before, is still to be asked' }
            $item = "threat:$name#" + (Get-Said $at)
            if ($seen.ContainsKey($item)) { $seen[$item]++; $item = "$item#$($seen[$item])" } else { $seen[$item] = 1 }
            $rows += New-MetricRow $item $word 'threat' ("kind=finding | what=$name | became=$word | stands=" + $(if ($stands) { 'yes' } else { 'no' }) +
                " | found=" + (Get-Said $at) + " | changed=" + (Get-Said $found.LastThreatStatusChangeTime) +
                " | where=" + $(if ($places.Count) { $places[0][1] } else { 'not said' }) + " | still_there=$there | more_places=" + [Math]::Max(0, $places.Count - 1) +
                " | by=" + $(if ($found.ProcessName) { Get-Clean $found.ProcessName } else { 'not said' }) +
                " | account=" + (Get-Clean $found.DomainUser) +
                " | ran=" + $(if ($ran.ContainsKey([string]$found.CurrentThreatExecutionStatusID)) { $ran[[string]$found.CurrentThreatExecutionStatusID] } else { 'not known' }) +
                " | active_now=" + $(if ($active[$id]) { 'yes' } else { 'no' }) + " | severity=" + $(if ($grave.ContainsKey($id)) { $grave[$id] } else { 'not said' }) +
                " | read_from=Microsoft Defender | detail=$detail") $status
        }
        $read = 'Microsoft Defender'
    }
    catch { $rows += New-MetricRow 'threat' 'unreadable' 'unreadable' ("Defender's history is not read: " + (Get-Clean $_.Exception.Message)) }
}
$known = (Get-Setting 'HOST_AV_SERVICES' 'ekrn ERAAgent CSFalconService SentinelAgent SepMasterService McShield mfemms AVP bdservicehost EPSecurityService ntrtscan TmCCSF SAVService Sophos_Endpoint_Defense_Service cyserver ElasticEndpoint WRSVC fshoster MBAMService') -split '\s+'
foreach ($name in $known) {
    if (-not $name -or -not $services.ContainsKey($name)) { continue }
    $others += $name
    $state = if ($services[$name] -eq 'Running') { 'running' } else { 'not running' }
    $rows += New-MetricRow "scanner:$name" 'not read' 'unreadable' "what $name ($state) found is not read here: ask its own console"
}
if ($read -eq 'nothing' -and -not $others.Count -and -not @($rows | Where-Object { $_.metric_unit -eq 'unreadable' }).Count) {
    $rows += New-MetricRow 'scanner:none' 'none found' 'scanner' 'kind=scanner | what=none | became=none found | detail=neither Defender nor a service of HOST_AV_SERVICES is here: nothing looks for malware on this host'
}
$rows += New-MetricRow 'threats' $count 'summary' ("still_standing=$standing | dealt_with_and_recent=$fresh | recent_seconds=$recent | days_read=$days | read_from=$read | not_read=" +
    $(if ($others.Count) { $others -join ', ' } else { 'nothing' }) + " | account=" + [Environment]::UserName)
ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
