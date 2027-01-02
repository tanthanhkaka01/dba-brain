# SECURITY_HOST_ADMINS (Windows): who can be an administrator on this host.
#
# Why: a database's own files open on another machine, so whoever gets onto the host as an
# administrator can take them. This reads who that is, with the login dbabrain already has,
# changing nothing:
#
#   group:Administrators:<account>          members of the local Administrators group
#   group:Remote Desktop Users:<account>    members of the local Remote Desktop Users group
#   check:domain_admins_in_administrators   yes / no - is the domain's Domain Admins group a member
#   rdp:enabled                             yes / no - does the host accept Remote Desktop at all
#   leads_to_admin:<group>:<account>        (2.11) members of the groups whose rights end at an administrator's: Backup Operators
#                                           read and write any file of the host, Hyper-V Administrators hold every virtual machine
#                                           of it, docker-users drive an engine that runs as SYSTEM; on a domain controller Server,
#                                           Print and Account Operators. The message says which right it is
#   sshd:PasswordAuthentication             (2.11) of the OpenSSH server, where the host has one
#   key:administrators:<fingerprint>        (2.11) a key that opens EVERY account of Administrators: OpenSSH for Windows reads them
#                                           from one file, ProgramData\ssh\administrators_authorized_keys
#   key:<account>:<fingerprint>             (2.11) a key in the account's own profile; never the key itself
#
#   account:<name>                          (2.11) every account of this host, enabled or disabled: administrator or not, its password's age,
#                                           its last sign-in. A domain controller has none of its own
#
# Every item is "<section>:<name>". A section that cannot be read is ONE row with metric_unit
# "unreadable", the section as its item and the reason as its message - never a missing row: the
# change alert skips a section that was unreadable on either read. The row "sections" names what this read is made of: a
# section the read before did not have is a baseline, not news.
#
# The groups are found by their well-known SIDs (S-1-5-32-544, S-1-5-32-555), so a localized
# Windows whose group is not called "Administrators" is read the same; the item keeps the English
# name so one estate reads one way. Members are read through ADSI's WinNT provider rather than
# Get-LocalGroupMember: that cmdlet fails outright on a group holding an orphaned SID (a deleted
# domain account), which is exactly the host an access review most needs to read.
#
# Status is always OK: an inventory. What alerts is a CHANGE between two reads (the metric's
# SECURITY_HOST_ADMINS_CHANGE, a store metric) - an account added to Administrators, Remote Desktop turned on.
$ErrorActionPreference = 'Stop'
function New-MetricRow($Item, $Value, $Unit, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = 'OK'; message = [string]$Message }
}
$rows = New-Object System.Collections.ArrayList
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
[void]$rows.Add((New-MetricRow 'read_as' $me 'summary' ("account=" + $me)))
[void]$rows.Add((New-MetricRow 'sections' 'group|check|rdp|leads_to_admin|sshd|key|account' 'summary' 'what this read is made of'))

function Get-Property($Object, $Name) {
    $Object.GetType().InvokeMember($Name, 'GetProperty', $null, $Object, $null)
}

$domainAdmins = $null
$sidUnknown = $false
$administrators = @(); $administratorsRead = $false
foreach ($group in @(@{ Sid = 'S-1-5-32-544'; Label = 'Administrators' }, @{ Sid = 'S-1-5-32-555'; Label = 'Remote Desktop Users' })) {
    $section = 'group:' + $group.Label
    try {
        $local = (New-Object System.Security.Principal.SecurityIdentifier($group.Sid)).Translate([System.Security.Principal.NTAccount]).Value.Split('\')[-1]
        $adsi = [ADSI]("WinNT://" + $env:COMPUTERNAME + "/" + $local + ",group")
        $found = $false
        foreach ($member in @($adsi.Invoke('Members'))) {
            $path = [string](Get-Property $member 'ADsPath')
            $class = [string](Get-Property $member 'Class')
            # WinNT://DOMAIN/name, or WinNT://DOMAIN/MACHINE/name for a local account.
            $parts = $path.Substring('WinNT://'.Length).Split('/')
            if ($parts.Length -ge 3 -and $parts[1] -ieq $env:COMPUTERNAME) { $account = $parts[1] + '\' + $parts[2]; $source = 'local' }
            elseif ($parts.Length -ge 2) { $account = $parts[0] + '\' + $parts[1]; $source = 'domain' }
            else { $account = $parts[0]; $source = 'unresolved' }
            # The member's SID: from the object itself, else by asking Windows for the account's.
            # Typed as byte[] before the constructor sees it - passed as it comes back from COM,
            # PowerShell unrolls the array into separate arguments and the constructor fails.
            $sid = ''
            try {
                [byte[]]$sidBytes = Get-Property $member 'objectSid'
                $sid = (New-Object System.Security.Principal.SecurityIdentifier -ArgumentList $sidBytes, 0).Value
            } catch { }
            if (-not $sid) {
                try { $sid = (New-Object System.Security.Principal.NTAccount($account)).Translate([System.Security.Principal.SecurityIdentifier]).Value } catch { }
            }
            if (-not $sid -and $account -match '^S-1-') { $sid = $account }
            if (-not $sid -and $group.Sid -eq 'S-1-5-32-544') { $sidUnknown = $true }
            if ($group.Sid -eq 'S-1-5-32-544') { $administrators += $sid }
            [void]$rows.Add((New-MetricRow ($section + ':' + $account) $class 'account' ("group=" + $group.Label + ", local_name=" + $local + ", account=" + $account + ", class=" + $class + ", source=" + $source + ", sid=" + $sid)))
            # Domain Admins is the domain's RID 512, whatever the domain calls it.
            if ($group.Sid -eq 'S-1-5-32-544' -and $sid -match '^S-1-5-21-.*-512$') { $found = $true }
        }
        if ($group.Sid -eq 'S-1-5-32-544') { $domainAdmins = $found; $administratorsRead = $true }
    }
    catch {
        [void]$rows.Add((New-MetricRow $section 'unreadable' 'unreadable' ("as " + $me + ": " + $_.Exception.Message)))
    }
}
if ($null -eq $domainAdmins) {
    [void]$rows.Add((New-MetricRow 'check' 'unreadable' 'unreadable' 'local Administrators could not be read, so whether Domain Admins is in it is not known'))
}
elseif (-not $domainAdmins -and $sidUnknown) {
    # "no" would be a guess: Domain Admins is known by its SID, and one member's was not read.
    [void]$rows.Add((New-MetricRow 'check' 'unreadable' 'unreadable' 'the SID of a member of local Administrators could not be read, so whether one of them is Domain Admins (RID 512) is not known'))
}
else {
    $text = 'no'
    if ($domainAdmins) { $text = 'yes' }
    [void]$rows.Add((New-MetricRow 'check:domain_admins_in_administrators' $text 'setting' 'the domain group with RID 512 (Domain Admins) among the members of local Administrators'))
}

try {
    $deny = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server' -Name fDenyTSConnections).fDenyTSConnections
    $text = 'yes'
    if ([int]$deny -ne 0) { $text = 'no' }
    [void]$rows.Add((New-MetricRow 'rdp:enabled' $text 'setting' ("fDenyTSConnections=" + $deny)))
}
catch {
    [void]$rows.Add((New-MetricRow 'rdp' 'unreadable' 'unreadable' ("as " + $me + ": " + $_.Exception.Message)))
}

# --- the host's own accounts --------------------------------------------------------------------------------------------
# The value is "enabled" or "disabled" and no more: a password's age and a sign-in change every day, and who becomes an administrator is told by the group's row.
try {
    if ([int](Get-WmiObject Win32_ComputerSystem).DomainRole -lt 4) {
        foreach ($one in @(Get-WmiObject Win32_UserAccount -Filter "LocalAccount=True")) {
            if (-not $one) { continue }
            $power = 'not known'; if ($administrators -contains $one.SID) { $power = 'yes' } elseif ($administratorsRead -and -not $sidUnknown) { $power = 'no' }
            $days = 'not read'; $last = 'not read'
            try {
                $user = [ADSI]("WinNT://./" + $one.Name + ",user")
                $days = [string][int][math]::Floor([double]$user.PasswordAge.Value / 86400)
                $last = 'never'; try { $last = ([datetime]$user.LastLogin.Value).ToString('yyyy-MM-dd') } catch { }
            } catch { }
            $ends = 'no'; if ($one.PasswordExpires) { $ends = 'yes' }; $builtIn = 'no'; if ($one.SID -match '-500$') { $builtIn = 'yes' }
            $state = 'enabled'; $on = 'yes'; if ($one.Disabled) { $state = 'disabled'; $on = 'no' }
            [void]$rows.Add((New-MetricRow ('account:' + $one.Name) $state 'account' ("account=" + $env:COMPUTERNAME + '\' + $one.Name + ", switched_on=" + $on + ", administrator=" + $power + ", password_days=" + $days + ", password_ends=" + $ends + ", last_sign_in=" + $last + ", built_in_administrator=" + $builtIn)))
        }
    }
}
catch {
    [void]$rows.Add((New-MetricRow 'account' 'unreadable' 'unreadable' ("as " + $me + ": " + $_.Exception.Message)))
}

# --- the groups that lead there ----------------------------------------------------------------------------------------
# By SID where Windows gives one, so a localized name is read the same; docker-users is made by Docker's installer, by this name.
foreach ($group in @(
    @{ Sid = 'S-1-5-32-551'; Label = 'Backup Operators'; Right = 'reads and writes any file of the host, whatever its rights say: the databases and the accounts among them' },
    @{ Sid = 'S-1-5-32-578'; Label = 'Hyper-V Administrators'; Right = 'holds every virtual machine of the host and their disks' },
    @{ Sid = 'S-1-5-32-547'; Label = 'Power Users'; Right = 'installs programs and services on Windows 2003; no more than a user from 2008 on' },
    @{ Sid = 'S-1-5-32-549'; Label = 'Server Operators'; Right = 'changes the services of a domain controller' },
    @{ Sid = 'S-1-5-32-550'; Label = 'Print Operators'; Right = 'loads drivers into the system, on a domain controller above all' },
    @{ Sid = 'S-1-5-32-548'; Label = 'Account Operators'; Right = 'changes the accounts of the domain' },
    @{ Sid = ''; Label = 'docker-users'; Right = 'drives the Docker engine, which runs as SYSTEM and mounts any folder' })) {
    # Asked of the host's own accounts first, by number or by name: a group this Windows does not have has nobody in it. Only one that is
    # there is bound, once, and as '.': by the host's name every bind looks that name up on the network, which took seconds each on a
    # server in a workgroup, and seven groups asked twice were more than the minute this read has.
    $local = $group.Label
    try {
        if ($group.Sid) { $local = (New-Object System.Security.Principal.SecurityIdentifier($group.Sid)).Translate([System.Security.Principal.NTAccount]).Value.Split('\')[-1] }
        else { [void](New-Object System.Security.Principal.NTAccount($env:COMPUTERNAME, $local)).Translate([System.Security.Principal.SecurityIdentifier]) }
    } catch { continue }
    try {
        foreach ($member in @(([ADSI]("WinNT://./" + $local + ",group")).Invoke('Members'))) {
            $parts = ([string](Get-Property $member 'ADsPath')).Substring('WinNT://'.Length).Split('/')
            $account = ($parts[([math]::Max(0, $parts.Length - 2))..($parts.Length - 1)]) -join '\'
            [void]$rows.Add((New-MetricRow ('leads_to_admin:' + $group.Label + ':' + $account) ([string](Get-Property $member 'Class')) 'account' ("group=" + $group.Label + ", local_name=" + $local + ", account=" + $account + ", right=" + $group.Right)))
        }
    }
    catch {
        # 2220, no such group: a number Windows knows the name of, and a group only a domain controller has.
        $why = $_.Exception; while ($why.InnerException) { $why = $why.InnerException }
        if (($why.HResult -band 0xFFFF) -eq 2220) { continue }
        [void]$rows.Add((New-MetricRow ('leads_to_admin:' + $group.Label) 'unreadable' 'unreadable' ("as " + $me + ": " + $_.Exception.Message)))
    }
}

# --- OpenSSH ------------------------------------------------------------------------------------------------------------
function Get-KeyRows($Account, $File, $Opens) {
    foreach ($line in @([System.IO.File]::ReadAllLines($File))) {
        $line = $line.Trim()
        if (-not $line -or $line.StartsWith('#')) { continue }
        # [options] type blob [comment]: the blob is the word after the type, and options may hold blanks inside quotes.
        if ($line -notmatch '(^|\s)((?:ssh|ecdsa|sk-ssh|sk-ecdsa)-\S+)\s+(AAAA[A-Za-z0-9+/=]+)(?:\s+(.*))?$') { continue }
        $type = $matches[2]; $blob = $matches[3]; $comment = [string]$matches[4]
        $limits = $line.Substring(0, $line.IndexOf($type)).Trim()
        try { $print = 'SHA256:' + [Convert]::ToBase64String([System.Security.Cryptography.SHA256]::Create().ComputeHash([Convert]::FromBase64String($blob))).TrimEnd('=') }
        catch { $print = 'not a key' }
        $value = $type; if ($limits) { $value = $type + ', limited' } else { $limits = 'none' }
        New-MetricRow ('key:' + $Account + ':' + $print) $value 'key' ("account=" + $Account + ", opens=" + $Opens + ", file=" + $File + ", comment=" + ($comment -replace ',', ' ') + ", limits=" + ($limits -replace ',', ' '))
    }
}
$service = Get-WmiObject Win32_Service -Filter "Name='sshd'" -ErrorAction SilentlyContinue
$config = Join-Path $env:ProgramData 'ssh\sshd_config'
if (-not $service -and -not (Test-Path -LiteralPath $config)) {
    [void]$rows.Add((New-MetricRow 'sshd_installed' 'no' 'summary' 'no OpenSSH server on this host'))
}
else {
    $global = @{}; $forAdministrators = $null; $inMatch = $false
    try {
        foreach ($line in @([System.IO.File]::ReadAllLines($config))) {
            $line = ($line -replace '#.*$', '').Trim()
            if ($line -notmatch '^(\S+?)(?:\s*=\s*|\s+)(.+)$') { continue }
            $keyword = $matches[1].ToLower(); $said = $matches[2].Trim().Trim('"')
            if ($keyword -eq 'match') { $inMatch = $said }
            elseif (-not $inMatch) { if (-not $global.ContainsKey($keyword)) { $global[$keyword] = $said } }
            elseif ($keyword -eq 'authorizedkeysfile' -and $inMatch -match '(?i)^group\s+"?administrators"?$') { $forAdministrators = $said }
        }
        $state = 'not running'; if ($service) { $state = [string]$service.State + ', starts ' + [string]$service.StartMode }
        $value = 'yes'; $source = 'the default: ' + $config + ' does not say'
        if ($global.ContainsKey('passwordauthentication')) { $value = $global['passwordauthentication'].ToLower(); $source = $config }
        [void]$rows.Add((New-MetricRow 'sshd:PasswordAuthentication' $value 'setting' ("source=" + $source + ", service=" + ($state -replace ',', ' '))))
        $own = '.ssh/authorized_keys'; if ($global.ContainsKey('authorizedkeysfile')) { $own = ($global['authorizedkeysfile'] -split '\s+')[0].Trim('"') }
        if ($forAdministrators) {
            $file = $forAdministrators -replace '__PROGRAMDATA__', $env:ProgramData -replace '/', '\'
            if (Test-Path -LiteralPath $file) { foreach ($row in @(Get-KeyRows 'administrators' $file 'every account of the group Administrators')) { if ($row) { [void]$rows.Add($row) } } }
        }
        foreach ($profile in @(Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList')) {
            $sid = $profile.PSChildName
            if ($sid -notmatch '^S-1-5-21-') { continue }
            $home_ = [string](Get-ItemProperty -LiteralPath $profile.PSPath).ProfileImagePath
            $file = $own -replace '%h', $home_ -replace '/', '\'
            if (-not [System.IO.Path]::IsPathRooted($file)) { $file = Join-Path $home_ $file }
            if (-not (Test-Path -LiteralPath $file)) { continue }
            $account = $sid; try { $account = (New-Object System.Security.Principal.SecurityIdentifier($sid)).Translate([System.Security.Principal.NTAccount]).Value } catch { }
            $opens = 'this account'; if ($forAdministrators) { $opens = 'this account while it is not in Administrators: for those the server reads the other file alone' }
            foreach ($row in @(Get-KeyRows $account $file $opens)) { if ($row) { [void]$rows.Add($row) } }
        }
    }
    catch {
        [void]$rows.Add((New-MetricRow 'sshd' 'unreadable' 'unreadable' ("as " + $me + ": " + $_.Exception.Message)))
        [void]$rows.Add((New-MetricRow 'key' 'unreadable' 'unreadable' ("as " + $me + ": " + $_.Exception.Message)))
    }
}

ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
