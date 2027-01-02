$ErrorActionPreference = 'Stop'
# SECURITY_HOST_SESSIONS (Windows): who is signed in to this host now, and which of them somebody left behind.
#
#   session:<account>#<signed in, UTC>   one desktop session, at the console or over Remote Desktop; the value is the seconds since its last input
#   sessions                             how many there are, how many are a domain administrator's, and after how long this host ends one by itself
#
# While a session is open, disconnected or not, Windows keeps with it what signs in elsewhere as its account: whoever is an administrator of this
# host can take it. So a domain administrator's session left on a host that is no domain controller is a way from this host to every other. That
# is the one thing graded here: WARNING once nobody has touched it for HOST_SESSION_LEFT_SECONDS (86400). Every other row is LOGGING.
#
# An account is judged by what it may do and not by its name: the groups Windows wrote down when the account last signed in here (Group Policy's
# GroupMembership), so nobody asks a domain controller. No group known: said so, 'not known', and never taken for an ordinary one.
# Read from the session list itself (wtsapi32), whose times and states are the same in every language. No password, hash or ticket is read, ever.
function New-MetricRow($Item, $Value, $Unit, $Message, $Status = 'LOGGING') {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = $Status; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return $value }
    return $Default
}
function Get-Clean($Text) { return (([string]$Text) -replace '[|\r\n\t]', ' ').Trim() }
function Get-Utc($Ticks) { if ($Ticks -gt 0) { return [DateTime]::FromFileTimeUtc($Ticks) }; return $null }
function Get-Said($Time) { if ($Time) { return $Time.ToString('yyyy-MM-ddTHH:mm:ssZ') }; return 'not known' }
function Get-Sid($Account) { try { return (New-Object Security.Principal.NTAccount($Account)).Translate([Security.Principal.SecurityIdentifier]).Value } catch { return $null } }
function Get-Power($Account, $Sid) {
    # 'domain admin', 'administrator of this host', 'ordinary' or 'not known', and what says so.
    $local = ($Account -split '\\')[0] -eq $env:COMPUTERNAME
    if (-not $Sid) { return @('not known', 'the account has no SID here') }
    $groups = @()
    $kept = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Group Policy\$Sid\GroupMembership" -ErrorAction SilentlyContinue
    if ($kept) { $groups = @($kept.PSObject.Properties | Where-Object { $_.Name -match '^Group\d+$' } | ForEach-Object { [string]$_.Value }) }
    if (-not $local) {
        if ($Sid -match '^S-1-5-21-.+-500$') { return @('domain admin', 'the built-in administrator of the domain') }
        $names = @{ '512' = 'Domain Admins'; '518' = 'Schema Admins'; '519' = 'Enterprise Admins' }
        $high = @($groups | Where-Object { $_ -match '^S-1-5-21-.+-(512|518|519)$' } | ForEach-Object { $names[($_ -split '-')[-1]] } | Sort-Object -Unique)
        if ($high.Count) { return @('domain admin', ('a member of ' + ($high -join ', '))) }
    }
    elseif ($Sid -match '-500$') { return @('administrator of this host', 'the built-in administrator') }
    if ($groups -contains 'S-1-5-32-544' -or $script:admins -contains $Sid) { return @('administrator of this host', 'a member of its Administrators') }
    if ($groups.Count) { return @('ordinary', "none of its $($groups.Count) groups leads to an administrator") }
    return @('not known', 'Windows has written down no groups of it here')
}
$rows = @(); $limit = [int](Get-Setting 'HOST_SESSION_LEFT_SECONDS' 86400); $strong = 0; $left = 0; $leftHere = 0; $count = 0
$role = (Get-WmiObject Win32_ComputerSystem).DomainRole        # 4, 5: a domain controller, where a domain administrator belongs
$script:admins = @()
try {
    $group = (New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-544').Translate([Security.Principal.NTAccount]).Value.Split('\')[1]
    $script:admins = @(([adsi]"WinNT://./$group,group").psbase.Invoke('Members') | ForEach-Object { (New-Object Security.Principal.SecurityIdentifier(([adsi]$_).objectSid.Value, 0)).Value })
}
catch { }
try {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class DbabrainSessions {
    [StructLayout(LayoutKind.Sequential)] public struct Entry { public int Id; public IntPtr Name; public int State; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] public struct Info {
        public int State; public int SessionId; public int InBytes; public int OutBytes; public int InFrames; public int OutFrames; public int InPacked; public int OutPacked;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string Station;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 17)] public string Domain;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 21)] public string User;
        public long Connect; public long Disconnect; public long LastInput; public long Logon; public long Current; }
    [DllImport("wtsapi32.dll", SetLastError = true)] public static extern bool WTSEnumerateSessionsW(IntPtr server, int reserved, int version, out IntPtr list, out int count);
    [DllImport("wtsapi32.dll", SetLastError = true)] public static extern bool WTSQuerySessionInformationW(IntPtr server, int id, int what, out IntPtr buffer, out int bytes);
    [DllImport("wtsapi32.dll")] public static extern void WTSFreeMemory(IntPtr memory);
}
'@
    # Whence each session was last joined: the newest sign-in (21) or return (25) in the session log. The log is small, an old one is gone from it.
    $from = @{}
    try {
        foreach ($event in (Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-TerminalServices-LocalSessionManager/Operational'; Id = 21, 25 } -MaxEvents 400 -ErrorAction Stop)) {
            $said = ([xml]$event.ToXml()).Event.UserData.EventXML
            if ($said.Address -and -not $from.ContainsKey([string]$said.SessionID)) { $from[[string]$said.SessionID] = @([string]$said.User, [string]$said.Address) }
        }
    }
    catch { }
    # The programs of a session, by name: what a sign-out would end. Never a command line, it can hold a password.
    $programs = @{}
    foreach ($process in (Get-WmiObject Win32_Process -Property SessionId, Name, ExecutablePath)) {
        if ($process.ExecutablePath -and $process.ExecutablePath -notlike "$env:windir\*") {
            $id = [string]$process.SessionId
            if (-not $programs.ContainsKey($id)) { $programs[$id] = @{} }
            $programs[$id][$process.Name] = $true
        }
    }
    $list = [IntPtr]::Zero; $n = 0
    if (-not [DbabrainSessions]::WTSEnumerateSessionsW([IntPtr]::Zero, 0, 1, [ref]$list, [ref]$n)) { throw "the session list is refused, error $([Runtime.InteropServices.Marshal]::GetLastWin32Error())" }
    $step = [Runtime.InteropServices.Marshal]::SizeOf([type]'DbabrainSessions+Entry')
    for ($i = 0; $i -lt $n; $i++) {
        $entry = [Runtime.InteropServices.Marshal]::PtrToStructure([IntPtr]($list.ToInt64() + $i * $step), [type]'DbabrainSessions+Entry')
        $buffer = [IntPtr]::Zero; $bytes = 0
        if (-not [DbabrainSessions]::WTSQuerySessionInformationW([IntPtr]::Zero, $entry.Id, 24, [ref]$buffer, [ref]$bytes)) {
            $why = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
            if ($why -ne 7022 -and $why -ne 2) { $rows += New-MetricRow "session:$($entry.Id)" 'unreadable' 'unreadable' "session $($entry.Id) is not read, error $why" }      # 7022, 2: it ended meanwhile
            continue
        }
        $one = [Runtime.InteropServices.Marshal]::PtrToStructure($buffer, [type]'DbabrainSessions+Info')
        [DbabrainSessions]::WTSFreeMemory($buffer)
        if (-not $one.User) { continue }                       # services, the listener, a console nobody is signed in to
        $count++
        $account = Get-Clean ($one.Domain + '\' + $one.User)
        $power = Get-Power $account (Get-Sid $account)
        $state = if ($one.State -eq 0) { 'open' } elseif ($one.State -eq 4) { 'disconnected' } else { "state $($one.State)" }
        $touched = Get-Utc ([Math]::Max($one.LastInput, $one.Disconnect))
        if (-not $touched) { $touched = Get-Utc $one.Logon }
        $idle = if ($touched) { [int64][Math]::Max(0, ((Get-Date).ToUniversalTime() - $touched).TotalSeconds) } else { -1 }
        $for = if ($idle -lt 0) { 'not known' } elseif ($idle -ge 86400) { "$([Math]::Floor($idle / 86400)) d $([Math]::Floor($idle % 86400 / 3600)) h" } else { "$([Math]::Floor($idle / 3600)) h $([Math]::Floor($idle % 3600 / 60)) min" }
        $address = 'not known'
        $known = $from[[string]$entry.Id]
        if ($known -and $known[0] -eq $account) { $address = if ($known[1] -eq 'LOCAL') { 'at the console' } else { $known[1] } }
        $runs = @(if ($programs.ContainsKey([string]$entry.Id)) { $programs[[string]$entry.Id].Keys | Sort-Object })
        $status = 'LOGGING'; $detail = $power[1]
        if ($power[0] -eq 'domain admin') {
            $strong++
            if ($role -ge 4) { $detail += '; this host is a domain controller' }
            elseif ($idle -ge $limit) { $status = 'WARNING'; $left++; $detail += '; whoever is an administrator of this host can go on from here as this account' }
        }
        elseif ($power[0] -eq 'administrator of this host' -and $one.State -eq 4 -and $idle -ge $limit) { $leftHere++; $detail += '; left behind: it opens this host, not the others' }
        $rows += New-MetricRow ("session:$account#" + (Get-Said (Get-Utc $one.Logon))) $idle 'seconds idle' ("kind=desktop session | account=$account | power=$($power[0]) | state=$state | left_for=$for | signed_in=" + (Get-Said (Get-Utc $one.Logon)) +
            " | last_touched=" + (Get-Said $touched) + " | from=$address | at=" + $(if ($one.Station) { Get-Clean $one.Station } else { 'no window' }) + " | session_id=$($entry.Id) | programs=" +
            $(if ($runs.Count) { Get-Clean ((@($runs | Select-Object -First 8) -join ', ') + $(if ($runs.Count -gt 8) { " and $($runs.Count - 8) more" })) } else { "none but Windows' own" }) + " | detail=$detail") $status
    }
    [DbabrainSessions]::WTSFreeMemory($list)
}
catch {
    $count = 'not read'
    $rows += New-MetricRow 'session' 'unreadable' 'unreadable' ('who is signed in is not read: ' + $_.Exception.Message)
}
$ends = 'not read'
try {
    $setting = Get-WmiObject -Namespace root\cimv2\TerminalServices -Class Win32_TSSessionSetting -Filter "TerminalName='RDP-Tcp'"
    if ($setting) { $ends = if ([int64]$setting.DisconnectedSessionLimit -gt 0) { "$([int64]$setting.DisconnectedSessionLimit / 60000) min" } else { 'never' } }
}
catch { }
$rows += New-MetricRow 'sessions' $count 'summary' ("domain_admins=$strong | left_behind=$left | administrators_of_this_host_left_behind=$leftHere | left_after_seconds=$limit | a_disconnected_session_ends_after=$ends | domain_controller=" + $(if ($role -ge 4) { 'yes' } else { 'no' }) + " | account=" + [Environment]::UserName)
ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
