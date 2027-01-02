$ErrorActionPreference = 'Stop'
# SECURITY_HOST_CREDENTIALS (Windows): where on this host an account's password lies, or what stands for it, and what guards it.
#
#   service:<name>          a service that signs in as an account of its own: Windows keeps the password on the disk
#   task:<path>             a scheduled task saved with a password: the same
#   apppool:<name>          an IIS application pool, virtual:<path> a virtual directory: the password is in applicationHost.config
#   autologon               the account this host signs in by itself at start, its password in clear in the registry
#   program:<account>       a domain account that runs programs outside a desktop session and is none of the above
#   guard:<what>            Credential Guard, LSA protection, passwords in clear in memory, cached sign-ins, local accounts over the network,
#                           Restricted Admin, and who changes the local administrator's password
#   credentials             how many, and how many of them are a domain administrator's
#
# Whoever is an administrator of this host can take every one of them, so an account must not lie here that reaches further than this host. Graded:
# WARNING where it is a domain administrator's (and this host no domain controller), for a sign-in password in clear in the registry, and where Windows
# keeps passwords in clear in memory. Every other row is LOGGING. Only names and settings are read: no password, hash, ticket or command line, ever.
function New-MetricRow($Item, $Value, $Unit, $Message, $Status = 'LOGGING') {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = $Status; message = [string]$Message }
}
function Get-Clean($Text) { return (([string]$Text) -replace '[|\r\n\t]', ' ').Trim() }
function Get-Registry($Path, $Name) { try { return (Get-ItemProperty -Path $Path -Name $Name -ErrorAction Stop).$Name } catch { return $null } }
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
function Get-Account($Name) {
    # 'DOMAIN\user' of what a service or a task calls its account; nothing for the accounts of Windows itself, whose password nobody has.
    $name = Get-Clean $Name
    if (-not $name -or $name -match '^(LocalSystem|SYSTEM|LocalService|NetworkService|LOCAL SERVICE|NETWORK SERVICE)$' -or $name -match '^S-1-5-(18|19|20)$' -or $name -match '^(NT AUTHORITY|NT SERVICE|IIS APPPOOL|Window Manager|Font Driver Host|NT VIRTUAL MACHINE)\\') { return $null }
    $sid = if ($name -match '^S-1-') { $name } else { Get-Sid ($name -replace '^\.\\', "$env:COMPUTERNAME\") }
    if ($sid) { try { $name = (New-Object Security.Principal.SecurityIdentifier $sid).Translate([Security.Principal.NTAccount]).Value } catch { } }
    if ($name -match '^(NT AUTHORITY|NT SERVICE|BUILTIN)\\') { return $null }
    return @(($name -replace '^\.\\', "$env:COMPUTERNAME\"), $sid)
}
function Add-Kept($Item, $Kind, $Name, $Where, $State) {
    $one = Get-Account $Name
    if (-not $one) { return }
    if ($one[0] -match '\$$') { $power = @('managed by Windows', 'a managed service account: nobody knows its password'); $status = 'LOGGING' }
    else {
        $power = Get-Power $one[0] $one[1]; $status = 'LOGGING'; $script:kept++
        if ($power[0] -eq 'domain admin') { $script:strong++; if ($script:role -lt 4) { $status = 'WARNING' } }
    }
    $script:seen[$one[0].ToLower()] = $true
    $script:rows += New-MetricRow $Item $one[0] 'account' ("kind=$Kind | what=" + (Get-Clean ($Item -replace '^[a-z]+:', '')) + " | account=$($one[0]) | power=$($power[0]) | kept=$Where | state=$State | detail=$($power[1])") $status
}
function Add-Guard($What, $State, $Detail, $Status = 'LOGGING') { $script:rows += New-MetricRow "guard:$What" $State 'guard' "kind=guard | what=$What | state=$State | detail=$Detail" $Status }
$script:rows = @(); $script:kept = 0; $script:strong = 0; $script:seen = @{}; $unread = @()
$script:role = (Get-WmiObject Win32_ComputerSystem).DomainRole        # 4, 5: a domain controller
$system = Get-WmiObject Win32_OperatingSystem; $windows = [version]$system.Version; $boot = $system.ConvertToDateTime($system.LastBootUpTime)
$script:admins = @()
try {
    $group = (New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-544').Translate([Security.Principal.NTAccount]).Value.Split('\')[1]
    $script:admins = @(([adsi]"WinNT://./$group,group").psbase.Invoke('Members') | ForEach-Object { (New-Object Security.Principal.SecurityIdentifier(([adsi]$_).objectSid.Value, 0)).Value })
}
catch { }
try {
    foreach ($service in (Get-WmiObject Win32_Service)) { Add-Kept "service:$($service.Name)" 'service' $service.StartName 'on the disk (LSA secret)' ("$($service.State), starts $($service.StartMode)") }
}
catch { $unread += 'services'; $script:rows += New-MetricRow 'service' 'unreadable' 'unreadable' ('the services are not read: ' + $_.Exception.Message) }
try {
    $schedule = New-Object -ComObject Schedule.Service; $schedule.Connect()
    $folders = New-Object Collections.Queue; $folders.Enqueue($schedule.GetFolder('\'))
    while ($folders.Count) {
        $folder = $folders.Dequeue()
        foreach ($inner in @($folder.GetFolders(0))) { $folders.Enqueue($inner) }
        foreach ($task in @($folder.GetTasks(1))) {                     # 1: the hidden ones too
            $as = $task.Definition.Principal
            if ($as.LogonType -eq 1 -or $as.LogonType -eq 6) { Add-Kept "task:$($task.Path)" 'scheduled task' $as.UserId 'on the disk (LSA secret)' $(if ($task.Enabled) { 'enabled' } else { 'disabled' }) }
        }
    }
}
catch { $unread += 'tasks'; $script:rows += New-MetricRow 'task' 'unreadable' 'unreadable' ('the scheduled tasks are not read: ' + $_.Exception.Message) }
$iis = "$env:windir\System32\inetsrv\config\applicationHost.config"
if (Test-Path $iis) {
    try {
        [xml]$config = [IO.File]::ReadAllText($iis)
        foreach ($pool in $config.SelectNodes('/configuration/system.applicationHost/applicationPools/add')) {
            $as = $pool.SelectSingleNode('processModel')
            if ($as -and $as.GetAttribute('identityType') -eq 'SpecificUser') { Add-Kept "apppool:$($pool.GetAttribute('name'))" 'IIS application pool' $as.GetAttribute('userName') 'in applicationHost.config' 'set' }
        }
        foreach ($folder in $config.SelectNodes('/configuration/system.applicationHost/sites/site/application/virtualDirectory[@userName]')) {
            if ($folder.GetAttribute('userName')) { Add-Kept ("virtual:" + $folder.ParentNode.ParentNode.GetAttribute('name') + $folder.ParentNode.GetAttribute('path') + ' ' + $folder.GetAttribute('path')) 'IIS virtual directory' $folder.GetAttribute('userName') 'in applicationHost.config' 'set' }
        }
    }
    catch { $unread += 'IIS'; $script:rows += New-MetricRow 'apppool' 'unreadable' 'unreadable' ('the configuration of IIS is not read: ' + $_.Exception.Message) }
}
$winlogon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
if (-not [string]::IsNullOrEmpty([string](Get-Registry $winlogon 'DefaultPassword'))) {
    $who = Get-Clean (Get-Registry $winlogon 'DefaultUserName'); $of = Get-Clean (Get-Registry $winlogon 'DefaultDomainName')
    $account = $(if ($of -and $of -ne '.') { $of } else { $env:COMPUTERNAME }) + '\' + $who; $power = Get-Power $account (Get-Sid $account); $script:kept++
    if ($power[0] -eq 'domain admin') { $script:strong++ }
    $script:rows += New-MetricRow 'autologon' $account 'account' ("kind=automatic sign-in | what=at the start of Windows | account=$account | power=$($power[0]) | kept=in clear in the registry (Winlogon, DefaultPassword) | state=" +
        $(if ([string](Get-Registry $winlogon 'AutoAdminLogon') -eq '1') { 'on' } else { 'off, the password is still there' }) + " | detail=every account of this host can read it; $($power[1])") 'WARNING'
}
try {
    # A network sign-in leaves nothing here, so PowerShell remoting's own host process is no finding. Older than PowerShell 4: the owners are not asked.
    if ((Get-Command Get-Process).Parameters.ContainsKey('IncludeUserName')) {
        foreach ($group in (Get-Process -IncludeUserName | Where-Object { $_.SessionId -eq 0 -and $_.UserName -and $_.ProcessName -notmatch '^(wsmprovhost|sshd|sftp-server|conhost)$' } | Group-Object UserName)) {
            $one = Get-Account $group.Name
            if (-not $one -or $script:seen.ContainsKey($one[0].ToLower()) -or ($one[0] -split '\\')[0] -eq $env:COMPUTERNAME -or $one[0] -match '\$$' -or $one[0] -like "*\$([Environment]::UserName)") { continue }
            Add-Kept "program:$($one[0])" 'running program' $one[0] 'in memory while it runs' ((@($group.Group | ForEach-Object { $_.ProcessName } | Sort-Object -Unique | Select-Object -First 6)) -join ', ')
        }
    }
}
catch { $unread += 'programs' }
$lsa = 'HKLM:\SYSTEM\CurrentControlSet\Control\Lsa'
$credentialGuard = 'not in this Windows'
if ($windows.Major -ge 10) {
    try { $running = @((Get-WmiObject -Namespace root\Microsoft\Windows\DeviceGuard -Class Win32_DeviceGuard).SecurityServicesRunning); $credentialGuard = if ($running -contains 1) { 'on' } else { 'off' } } catch { $credentialGuard = 'not read' }
}
Add-Guard 'Credential Guard' $credentialGuard 'where it is on, the hash and the main ticket of a sign-in are out of reach of an administrator of this host; an open session is still one'
$seenProtected = $null
try { $seenProtected = Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Wininit'; Id = 12; StartTime = $boot.AddMinutes(-5) } -MaxEvents 1 -ErrorAction Stop } catch { }
$asked = Get-Registry $lsa 'RunAsPPL'
Add-Guard 'LSA protection' $(if ($seenProtected) { 'on' } elseif ($asked) { 'set, not seen running' } else { 'off' }) 'where it is on, a program cannot simply read the memory in which Windows keeps the sign-ins'
$clear = Get-Registry 'HKLM:\SYSTEM\CurrentControlSet\Control\SecurityProviders\WDigest' 'UseLogonCredential'
$inClear = ($clear -eq 1) -or ($null -eq $clear -and $windows -lt [version]'6.3')
Add-Guard 'passwords in clear in memory' $(if ($inClear) { 'yes' } else { 'no' }) $(if ($clear -eq 1) { 'WDigest is switched on (UseLogonCredential = 1): Windows keeps the password itself of everybody who signs in' } elseif ($inClear) { 'Windows before 2012 R2 keeps the password itself unless UseLogonCredential is set to 0' } else { 'WDigest keeps none' }) $(if ($inClear) { 'WARNING' } else { 'LOGGING' })
$cached = Get-Registry $winlogon 'CachedLogonsCount'
Add-Guard 'cached sign-ins' $(if ($null -eq $cached) { '10' } else { [string]$cached }) 'how many domain accounts can sign in here without a domain controller; what is kept for it signs in nowhere, but a weak password can be guessed from it'
$full = (Get-Registry 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' 'LocalAccountTokenFilterPolicy') -eq 1
Add-Guard 'local accounts over the network' $(if ($full) { 'full rights' } else { 'rights cut' }) $(if ($full) { 'LocalAccountTokenFilterPolicy = 1: a local administrator may do everything over the network; where hosts share its password, one opens all' } else { "Windows' default: a local administrator other than the built-in one has no administrator's rights over the network" })
$restricted = Get-Registry $lsa 'DisableRestrictedAdmin'
Add-Guard 'Restricted Admin' $(if ($restricted -eq 0 -and $null -ne $restricted) { 'accepted' } else { 'not accepted' }) 'Remote Desktop that leaves no credentials here (mstsc /restrictedAdmin); it also lets a hash open a desktop'
$laps = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\LAPS', 'HKLM:\SOFTWARE\Microsoft\Policies\LAPS', 'HKLM:\SOFTWARE\Policies\Microsoft Services\AdmPwd') | Where-Object { Test-Path $_ }
$age = 'its age is not read'
try {
    $builtin = Get-WmiObject Win32_UserAccount -Filter "LocalAccount=True" | Where-Object { $_.SID -match '-500$' }
    if ($builtin -and $script:role -lt 4) { $days = [int](([adsi]"WinNT://./$($builtin.Name),user").PasswordAge.Value / 86400); $age = "$(Get-Clean $builtin.Name), $(if ($builtin.Disabled) { 'disabled' } else { 'enabled' }), password $days days old" }
}
catch { }
if ($script:role -lt 4) { Add-Guard "the local administrator's password" $(if ($laps) { 'changed by LAPS' } else { 'nobody changes it' }) $age }
$script:rows += New-MetricRow 'credentials' $script:kept 'summary' ("domain_admins=$($script:strong) | not_read=" + $(if ($unread.Count) { $unread -join ', ' } else { 'nothing' }) + " | domain_controller=" + $(if ($script:role -ge 4) { 'yes' } else { 'no' }) + " | account=" + [Environment]::UserName)
ConvertTo-Json -InputObject @($script:rows) -Depth 4 -Compress
