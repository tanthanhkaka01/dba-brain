$ErrorActionPreference = 'Stop'
# SECURITY_HOST_AUTOSTART (Windows): what starts by itself on this host, as whom, and who could put another program in its place.
#
#   service:<name>            a service that starts with Windows; its program is the DLL where svchost carries it. A service of a signed-in
#                             account is one entry, its pattern's: the copies Windows makes of it are named by the session (cbdhsvc_168016)
#   task:<path>               an enabled scheduled task, by the program of its first action
#   run:<where>:<name>        an entry of a Run or RunOnce key: the machine's (machine, machine32, once, once32) and each signed-in account's
#   startup:<whose>:<file>    a file of a Startup folder: everybody's (all) and each profile's
#   logon:<what>              Winlogon's Shell and Userinit
#   <section>:(in the Windows folder)   the entries whose program lies in the Windows folder and is Microsoft's, in one row: how many, and their names
#   sections, autostart       what was read, and how many
#
# A program that starts by itself is how something stays on a host after a restart. Each entry outside the Windows folder is a row whose value
# is its program, so SECURITY_HOST_AUTOSTART_CHANGE tells a new one, a missing one and one whose program is another. Those inside the Windows
# folder are Windows' own for the most part and would be two hundred rows a host: they are one row a section, whose value is another when one
# of them is. Where a program only carries another (cmd, powershell, rundll32, wscript ...), the files its command names are looked at too.
# Nothing else of a command is kept: it can hold a password.
# What Windows does to its own services by itself is no change: some it switches between automatic and on demand as it needs them (BITS with a
# transfer waiting, TrustedInstaller with an update). Those HOST_SWITCHED_SERVICES names are entries either way, until one is disabled.
#
# A path belongs to the account whose entry it is. %APPDATA% in a Run key, a task or a shortcut is that account's folder and not the one of the
# account that reads, so it is filled in from that profile; where the profile is not known the name stays, and whether the program is there is
# not asked. Of a shortcut the path is read from its own file: Windows, asked for it, answers a path under AppData for whoever asks.
#
# Graded - WARNING: an entry that starts for the whole machine (a service, a task that runs with nobody signed in or with the highest rights,
# the machine's Run keys and Startup folder, Winlogon) whose program an account that is no administrator of this host can replace - write the
# file, or take it out of its folder: whoever that is runs as the entry's account at the next start - or that lies in an account's own
# profile, where nothing lies that was installed for the machine. Every other row is LOGGING: also one whose folder such an account may only
# add a file to (what Windows gives Users in a folder made under C:\), which is said in may_add_beside and replaces nothing. An account is judged by what it may do and not by its name
# (Get-Power, as os/windows/036). Nothing is changed on the host.
function New-MetricRow($Item, $Value, $Unit, $Message, $Status = 'LOGGING') {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = $Status; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return $value }
    return $Default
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
function Test-File($Path) { try { return [IO.File]::Exists([string]$Path) } catch { return $false } }
function Test-There($Path) { try { return ([IO.File]::Exists([string]$Path) -or [IO.Directory]::Exists([string]$Path)) } catch { return $false } }
function Get-Maker($Path) { try { return ([string][Diagnostics.FileVersionInfo]::GetVersionInfo([string]$Path).CompanyName).Trim() } catch { return '' } }
function Get-Leaf($Path) { return (([string]$Path) -split '\\')[-1] }
function Get-Folder($Path) { $text = [string]$Path; $at = $text.LastIndexOf('\'); if ($at -gt 0) { return $text.Substring(0, $at) }; return '' }
function Get-Full($Path) {
    # The path as Windows finds it: a bare name is looked for in System32 and the Windows folder, where the loader looks first.
    $path = ([string]$Path).Trim().Trim('"').Trim()
    if (-not $path) { return '' }
    $path = ($path -replace '^\\\?\?\\', '') -replace '^\\?SystemRoot\\', ($env:windir + '\')
    if ($path -match '^[A-Za-z]:\\' -or $path.StartsWith('\\')) { return $path }
    foreach ($name in @($path, "$path.exe")) {
        foreach ($folder in @("$env:windir\System32", $env:windir)) {
            $full = $folder + '\' + $name
            if (Test-File $full) { return $full }
        }
    }
    return $path
}
function Expand-For($Text, $Folder) {
    # The variables of a text: those each account has of its own from the folder of its profile, the others from Windows. Without a folder an
    # account's own stay as they are written.
    $text = [string]$Text; $own = @{ USERPROFILE = ''; APPDATA = '\AppData\Roaming'; LOCALAPPDATA = '\AppData\Local'; TEMP = '\AppData\Local\Temp'; TMP = '\AppData\Local\Temp' }
    foreach ($name in @($own.Keys)) { $text = [regex]::Replace($text, "(?i)%$name%", $(if ($Folder) { ($Folder + $own[$name]).Replace('$', '$$') } else { [char]1 + $name + [char]1 })) }
    foreach ($name in @('USERNAME', 'HOMEPATH', 'HOMEDRIVE')) { $text = [regex]::Replace($text, "(?i)%$name%", ([char]1 + $name + [char]1)) }
    return [Environment]::ExpandEnvironmentVariables($text).Replace([string][char]1, '%')
}
function Read-Link($File) {
    # @(program, arguments) as a shortcut's own file holds them ([MS-SHLLINK]); no program where it names none, as one of an installer's does.
    $b = [IO.File]::ReadAllBytes($File); $target = ''; $texts = @{}
    if ($b.Length -lt 76 -or [BitConverter]::ToInt32($b, 0) -ne 76) { return @('', '') }
    $wide = { param($From) $n = $From; while ($n + 1 -lt $b.Length -and ($b[$n] -or $b[$n + 1])) { $n += 2 }; [Text.Encoding]::Unicode.GetString($b, $From, $n - $From) }
    $plain = { param($From) $n = $From; while ($n -lt $b.Length -and $b[$n]) { $n++ }; [Text.Encoding]::Default.GetString($b, $From, $n - $From) }
    $flags = [BitConverter]::ToInt32($b, 20); $at = 76
    if ($flags -band 1) { $at += 2 + [BitConverter]::ToUInt16($b, $at) }
    if ($flags -band 2) {
        $kinds = [BitConverter]::ToInt32($b, $at + 8)
        $rest = & $plain ($at + [BitConverter]::ToInt32($b, $at + 24))
        if ($kinds -band 1) {
            if ([BitConverter]::ToInt32($b, $at + 4) -ge 36) { $target = (& $wide ($at + [BitConverter]::ToInt32($b, $at + 28))) + (& $wide ($at + [BitConverter]::ToInt32($b, $at + 32))) }
            else { $target = (& $plain ($at + [BitConverter]::ToInt32($b, $at + 16))) + $rest }
        }
        elseif ($kinds -band 2) { $net = $at + [BitConverter]::ToInt32($b, $at + 20); $target = (& $plain ($net + [BitConverter]::ToInt32($b, $net + 8))) + '\' + $rest }
        $at += [BitConverter]::ToInt32($b, $at)
    }
    foreach ($bit in @(4, 8, 16, 32, 64)) {                                # its name, a relative path, the folder to start in, the arguments, the icon
        if (-not ($flags -band $bit)) { continue }
        $long = [BitConverter]::ToUInt16($b, $at); $at += 2
        if ($flags -band 128) { $texts[$bit] = [Text.Encoding]::Unicode.GetString($b, $at, $long * 2); $at += $long * 2 } else { $texts[$bit] = [Text.Encoding]::Default.GetString($b, $at, $long); $at += $long }
    }
    while (-not $target -and $at + 8 -lt $b.Length) {
        $size = [BitConverter]::ToInt32($b, $at); if ($size -lt 8) { break }
        if ([BitConverter]::ToUInt32($b, $at + 4) -eq 2684354561 -and $size -ge 788) { $target = & $wide ($at + 268) }     # a path with variables in it
        $at += $size
    }
    return @($target, [string]$texts[32])
}
function Get-Program($Command, $Folder = '') {
    # The program of a command and what follows it: "C:\a b\x.exe" -k, C:\a\x.exe -k, and without quotes the longest beginning that is a file.
    $text = Expand-For ([string]$Command).Trim() $Folder
    if ($text -match '^"([^"]+)"\s*(.*)$') { return @($Matches[1], $Matches[2]) }
    $parts = @($text -split '\s+' | Where-Object { $_ })
    if (-not $parts.Count) { return @('', '') }
    for ($n = $parts.Count; $n -gt 1; $n--) {
        $path = $parts[0..($n - 1)] -join ' '
        if ($path -match '^[A-Za-z]:\\' -and (Test-File $path)) { return @($path, (@($parts | Select-Object -Skip $n) -join ' ')) }
    }
    return @($parts[0], (@($parts | Select-Object -Skip 1) -join ' '))
}
function Get-Named($Rest, $Folder = '') {
    # The files a command names, at most six: a quoted text or a word that is a path with a file's ending. Nothing else of the command is returned.
    $found = @()
    foreach ($match in [regex]::Matches((Expand-For $Rest $Folder), '"([^"]+)"|(\S+)')) {
        $word = if ($match.Groups[1].Success) { $match.Groups[1].Value } else { $match.Groups[2].Value }
        $path = (($word -split ',')[0]).Trim("'").Trim()
        if ($path -notmatch '^([A-Za-z]:\\|\\\\).*\.[A-Za-z0-9]{1,5}$') { continue }
        if ($found -notcontains $path) { $found += $path }
        if ($found.Count -ge 6) { break }
    }
    return , $found
}
function Test-Trusted($Sid, $Name) {
    # Windows itself, the administrators of this host, and CREATOR OWNER, whose rights go to whoever makes a file: no finding.
    if ($Sid -eq 'S-1-5-18' -or $Sid -eq 'S-1-5-32-544' -or $Sid -eq 'S-1-3-0' -or $Sid -like 'S-1-5-80-956008885-*') { return $true }
    if ($Sid -match '^S-1-5-21-.+-(500|512|518|519)$' -or $script:admins -contains $Sid) { return $true }
    if ($Sid -match '^S-1-5-21-') { $power = Get-Power $Name $Sid; return ($power[0] -eq 'domain admin' -or $power[0] -eq 'administrator of this host') }
    return $false
}
function Get-Writers($Path) {
    # Who, beside the administrators and Windows itself, can put another program in this one's place - write the file, or take it out of its
    # folder - and who may only add a file beside it: @{ replace; beside }, or $null where a list is not read.
    $replace = @{}; $beside = @{}; $folder = Get-Folder $Path
    foreach ($place in @($Path, $folder)) {
        if (-not $place) { continue }
        if (-not $script:lists.ContainsKey($place)) {
            $list = $null
            if (-not $place.StartsWith('\\')) { try { if (Test-There $place) { $list = @((Get-Acl -LiteralPath $place).Access) } else { $list = @() } } catch { $list = $null } }
            $script:lists[$place] = $list
        }
        $list = $script:lists[$place]
        if ($null -eq $list) { return $null }
        foreach ($rule in $list) {
            if ([string]$rule.AccessControlType -ne 'Allow') { continue }
            if ([int]$rule.PropagationFlags -band 2) { continue }             # for what is made inside it only: not for the folder itself
            $rights = [int]$rule.FileSystemRights
            # The file: written, deleted, or its list changed. The folder: a file taken out of it (delete, delete a child), or its list changed;
            # adding a file or a folder to it replaces nothing.
            $can = if ($place -ne $folder) { if ($rights -band 0x500D0006) { 'replace' } } elseif ($rights -band 0x100D0040) { 'replace' } elseif ($rights -band 0x40000006) { 'beside' }
            if (-not $can) { continue }
            $name = [string]$rule.IdentityReference
            $sid = try { $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } catch { $name }
            if (-not $script:trusted.ContainsKey($sid)) { $script:trusted[$sid] = [bool](Test-Trusted $sid $name) }
            if ($script:trusted[$sid]) { continue }
            if ($can -eq 'replace') { $replace[$sid] = Get-Clean $name } else { $beside[$sid] = Get-Clean $name }
        }
    }
    foreach ($sid in @($replace.Keys)) { $beside.Remove($sid) }
    return @{ replace = @($replace.Values | Sort-Object); beside = @($beside.Values | Sort-Object) }
}
function Get-Verdict($Machine, $Writers, $Whose) {
    # WARNING and why for what starts for the whole machine and somebody else can replace, or lies in an account's own folder; else LOGGING.
    if (-not $Machine) { return @('LOGGING', 'it starts for the account it belongs to') }
    if ($Writers -and @($Writers).Count) { return @('WARNING', ('its program can be replaced by ' + (@($Writers) -join ', ') + ': whoever that is runs here as the entry does, at the next start')) }
    if ($Whose) { return @('WARNING', "its program lies in the profile of $Whose and starts for the whole machine: nothing installed for the machine lies there") }
    return @('LOGGING', 'only administrators can replace its program')
}
function Add-Entry($Section, $Name, $Kind, $Command, $Machine, $As, $When, $Carried = $null, $Folder = '', $Behind = @()) {
    # One thing that starts by itself: judged, and kept for its own row or for the row of the Windows folder. One that is not understood
    # is a row that says so, and the others go on.
    try { Add-Judged $Section $Name $Kind $Command $Machine $As $When $Carried $Folder $Behind }
    catch {
        $script:total++
        $script:rows += New-MetricRow "${Section}:$Name" 'not understood' 'autostart' ("kind=$Kind | what=" + (Get-Clean $Name) + " | program=not understood | through=- | account=" + (Get-Clean $As) +
            " | starts=$When | for=" + $(if ($Machine) { 'the whole machine' } else { 'its own account' }) + " | is_there=not asked | holder= | owner= | more_files=0 | detail=its command is not understood, and who may write its program is not read: " + (Get-Clean $_.Exception.Message))
    }
}
function Add-Judged($Section, $Name, $Kind, $Command, $Machine, $As, $When, $Carried, $Folder = '', $Behind = @()) {
    $one = Get-Program $Command $Folder
    $full = Get-Full $one[0]
    $leaf = (Get-Leaf $full).ToLower()
    $through = '-'; $files = @($full)
    if ($Carried) { $through = $leaf -replace '\.exe$', ''; $files = @(Get-Full $Carried) }
    elseif (@($Behind).Count) { $through = $leaf -replace '\.exe$', ''; $files = @($full) + @($Behind) }
    elseif ($script:carriers -contains $leaf) { $named = Get-Named $one[1] $Folder; if ($named.Count) { $through = $leaf -replace '\.exe$', ''; $files = @($full) + $named } }
    $judged = @($files | Select-Object -Skip $(if ($through -ne '-' -and $files.Count -gt 1 -and -not @($Behind).Count) { 1 } else { 0 }))      # the carrier itself is Windows' own, a wrapper is not
    $inside = -not @($files | Where-Object { -not $_.ToLower().StartsWith($script:windows) }).Count
    $writers = @(); $adders = @(); $unread = $false; $whose = ''; $missing = @(); $nowhere = $false
    foreach ($file in $judged) {
        if ($file -notmatch '^([A-Za-z]:\\|\\\\)') { $nowhere = $true; continue }       # no path: a COM class the registry does not name
        $low = $file.ToLower()
        foreach ($folder in $script:homes.Keys) { if ($low.StartsWith($folder + '\')) { $whose = $script:homes[$folder] } }
        if (-not $file.StartsWith('\\') -and -not (Test-There $file)) { $missing += $file }
        $who = Get-Writers $file
        if ($null -eq $who) { $unread = $true } else { $writers += $who.replace; $adders += $who.beside }
    }
    $writers = @($writers | Sort-Object -Unique)
    $adders = @($adders | Sort-Object -Unique | Where-Object { $writers -notcontains $_ })
    $verdict = Get-Verdict $Machine $writers $whose
    $shown = if ($Carried) { Get-Full $Carried } elseif ($files.Count -gt 1) { $full + ' > ' + $files[1] } else { $full }
    $script:total++
    # In the Windows folder and no part of Windows: a program whose own words name another maker, or none, is a row like any outside it.
    # What a program says of itself is no proof - one that lies stays among Windows' own, whose value is another all the same.
    $foreign = @(); if ($inside) { foreach ($file in $judged) { if ($file -match '^[A-Za-z]:\\') { $maker = Get-Maker $file; if ($maker -notlike 'Microsoft*') { $foreign += $(if ($maker) { $maker } else { 'nobody it names' }) } } } }
    if ($inside -and -not $foreign.Count -and $verdict[0] -eq 'LOGGING' -and $Section -ne 'logon') {
        if (-not $script:own.ContainsKey($Section)) { $script:own[$Section] = @() }
        $script:own[$Section] += , @((Get-Clean $Name), $shown)
        return
    }
    if ($verdict[0] -eq 'WARNING') { $script:warned++ }
    $script:rows += New-MetricRow "${Section}:$Name" $shown 'autostart' ("kind=$Kind | what=" + (Get-Clean $Name) + " | program=" + (Get-Clean $shown) + " | through=$through | account=" + (Get-Clean $As) +
        " | starts=$When | for=" + $(if (-not $Machine) { 'its own account' } elseif ($As) { 'the whole machine' } else { 'the whole machine, as whoever signs in' }) + " | is_there=" + $(if ($nowhere) { 'not asked' } elseif ($missing.Count) { 'no' } else { 'yes' }) +
        " | holder=" + ($writers -join ', ') + " | owner=$whose | may_add_beside=" + ($adders -join ', ') + " | more_files=" + [Math]::Max(0, $files.Count - 2) +
        " | detail=$($verdict[1])" + $(if ($foreign.Count) { '; it lies in the Windows folder and is made by ' + (Get-Clean ($foreign[0])) } else { '' }) + $(if ($adders.Count) { '; a file put beside it replaces nothing, and is found first only by a command that names no folder' } else { '' }) +
        $(if ($unread -and -not $writers.Count) { '; who may write its program is not read' } else { '' })) $verdict[0]
}
function Get-Installed {
    # Every service as it is installed, by name: Type, Start and command. Read from the registry, where the pattern of a service of a signed-in
    # account stands whoever is signed in; Windows lists the copies alone.
    $found = @{}; $root = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey('SYSTEM\CurrentControlSet\Services')
    foreach ($name in $root.GetSubKeyNames()) {
        $key = try { $root.OpenSubKey($name) } catch { $null }
        if (-not $key) { continue }
        $found[$name] = @{ Type = [int]$key.GetValue('Type', 0); Start = [int]$key.GetValue('Start', -1); Command = [string]$key.GetValue('ImagePath', '') }
        $key.Close()
    }
    return $found
}
function Get-Dll($Name, $Command) {
    # The DLL svchost carries for a service, or $null where the service is a program of its own.
    if ((Get-Leaf (Get-Full (Get-Program $Command)[0])) -ne 'svchost.exe') { return $null }
    $dll = Get-Registry "HKLM:\SYSTEM\CurrentControlSet\Services\$Name\Parameters" 'ServiceDll'
    if (-not $dll) { $dll = Get-Registry "HKLM:\SYSTEM\CurrentControlSet\Services\$Name" 'ServiceDll' }
    if ($dll) { return [Environment]::ExpandEnvironmentVariables([string]$dll) }
}
function Get-Behind($Name, $Command) {
    # What a wrapper starts for a service: nssm and srvany are told it in the service's own Parameters. The page said who may replace nssm.exe, and
    # not that everybody could rewrite the run.bat it ran as an administrator. The program first, then the files its arguments name, in its folder too.
    if (@('nssm.exe', 'srvany.exe') -notcontains (Get-Leaf (Get-Full (Get-Program $Command)[0])).ToLower()) { return , @() }
    $kept = "HKLM:\SYSTEM\CurrentControlSet\Services\$Name\Parameters"
    $program = [Environment]::ExpandEnvironmentVariables([string](Get-Registry $kept 'Application')).Trim('"', ' '); if (-not $program) { return , @() }
    $folder = [Environment]::ExpandEnvironmentVariables([string](Get-Registry $kept 'AppDirectory')).Trim('"', ' ').TrimEnd('\')
    $words = [Environment]::ExpandEnvironmentVariables([string](Get-Registry $kept 'AppParameters'))
    if ($program -notmatch '^([A-Za-z]:\\|\\\\)' -and $folder -and (Test-File "$folder\$program")) { $program = "$folder\$program" }
    $found = @(Get-Full $program)
    foreach ($file in @(Get-Named $words)) { if ($file -and $found -notcontains $file) { $found += $file } }
    if ($folder) {
        foreach ($match in [regex]::Matches($words, '"([^"]+)"|(\S+)')) {
            $word = $(if ($match.Groups[1].Success) { $match.Groups[1].Value } else { $match.Groups[2].Value }) -replace '^\.\\', ''
            if ($word -match '^[\w.-]+(\\[\w.-]+)*\.[A-Za-z0-9]{1,5}$' -and (Test-File "$folder\$word") -and $found -notcontains "$folder\$word") { $found += "$folder\$word" }
        }
    }
    # A shell of Windows' own that only carries the others is no news: "nssm.exe > cmd.exe" hid the file that cmd ran.
    if ($found.Count -gt 1 -and $script:carriers -contains (Get-Leaf $found[0]).ToLower() -and $found[0].ToLower().StartsWith($script:windows)) { $found = @($found | Select-Object -Skip 1) }
    return , @($found | Select-Object -First 6)
}
function Get-Asked {
    # Which services are asked for: those that start with Windows, and those it switches by itself while they are on demand.
    $asked = "StartMode='Auto'"
    foreach ($name in @((Get-Setting 'HOST_SWITCHED_SERVICES' 'BITS TrustedInstaller') -split '[\s,]+' | Where-Object { $_ -match '^[\w.-]+$' })) { $asked += " OR (StartMode='Manual' AND Name='$name')" }
    return $asked
}
function Add-Services($Services, $Installed) {
    foreach ($service in $Services) {
        $kept = $Installed[[string]$service.Name]
        if ($kept -and ($kept.Type -band 0x80)) { continue }             # a session's copy: its pattern is below
        Add-Entry 'service' $service.Name 'service' $service.PathName $true ([string]$service.StartName) 'with Windows' (Get-Dll $service.Name $service.PathName) '' (Get-Behind $service.Name $service.PathName)
    }
    foreach ($name in @($Installed.Keys | Sort-Object)) {
        $kept = $Installed[$name]
        if (($kept.Type -band 0x40) -and -not ($kept.Type -band 0x80) -and $kept.Start -eq 2) { Add-Entry 'service' $name 'service' $kept.Command $true '' 'at a sign-in' (Get-Dll $name $kept.Command) }
    }
}
$script:rows = @(); $script:own = @{}; $script:lists = @{}; $script:trusted = @{}; $script:total = 0; $script:warned = 0; $unread = @()
$script:windows = ($env:windir + '\').ToLower()
$script:carriers = @('cmd.exe', 'powershell.exe', 'pwsh.exe', 'wscript.exe', 'cscript.exe', 'mshta.exe', 'rundll32.exe', 'regsvr32.exe', 'msiexec.exe', 'conhost.exe', 'forfiles.exe', 'wmic.exe')
$script:admins = @()
try {
    $group = (New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-544').Translate([Security.Principal.NTAccount]).Value.Split('\')[1]
    $script:admins = @(([adsi]"WinNT://./$group,group").psbase.Invoke('Members') | ForEach-Object { (New-Object Security.Principal.SecurityIdentifier(([adsi]$_).objectSid.Value, 0)).Value })
}
catch { }
# The profiles of accounts, by folder: what lies in one is its account's own.
$script:homes = @{}; $accounts = @{}
foreach ($key in @(Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList' -ErrorAction SilentlyContinue)) {
    $sid = Split-Path -Leaf $key.Name
    if ($sid -notmatch '^S-1-5-21-') { continue }
    $folder = [Environment]::ExpandEnvironmentVariables([string]$key.GetValue('ProfileImagePath'))
    $name = try { (New-Object Security.Principal.SecurityIdentifier $sid).Translate([Security.Principal.NTAccount]).Value } catch { $sid }
    if ($folder) { $script:homes[$folder.ToLower()] = $name; $accounts[$sid] = @($name, $folder) }
}
function Get-Home($As) {
    # The folder of the profile of whom a task names - by name, or by SID - or nothing: Windows' own accounts, and one that never signed in.
    if (-not $As) { return '' }
    $sid = if ($As -match '^S-1-') { $As } else { Get-Sid $As }
    if ($sid -and $accounts.ContainsKey($sid)) { return $accounts[$sid][1] }
    return ''
}
try {
    Add-Services (Get-WmiObject Win32_Service -Filter (Get-Asked)) (Get-Installed)
}
catch { $unread += 'services'; $script:rows += New-MetricRow 'service' 'unreadable' 'unreadable' ('the services are not read: ' + (Get-Clean $_.Exception.Message)) }
try {
    $schedule = New-Object -ComObject Schedule.Service; $schedule.Connect()
    $folders = New-Object Collections.Queue; $folders.Enqueue($schedule.GetFolder('\'))
    $moments = @{ '0' = 'on an event'; '6' = 'when idle'; '7' = 'when it is registered'; '8' = 'with Windows'; '9' = 'at a sign-in'; '11' = 'on a session change' }
    while ($folders.Count) {
        $folder = $folders.Dequeue()
        foreach ($inner in @($folder.GetFolders(0))) { $folders.Enqueue($inner) }
        foreach ($task in @($folder.GetTasks(1))) {                     # 1: the hidden ones too
            if (-not $task.Enabled) { continue }
            $definition = $task.Definition; $command = $null
            foreach ($action in @($definition.Actions)) {
                if ($action.Type -eq 0) { $command = '"' + ([string]$action.Path).Trim('"') + '" ' + [string]$action.Arguments; break }
                if ($action.Type -eq 5) {
                    $library = Get-Registry "HKLM:\SOFTWARE\Classes\CLSID\$($action.ClassId)\InprocServer32" '(default)'
                    if (-not $library) { $library = Get-Registry "HKLM:\SOFTWARE\Classes\CLSID\$($action.ClassId)\LocalServer32" '(default)' }
                    $command = if ($library) { [string]$library } else { '"COM class ' + $action.ClassId + ', whose program the registry does not name"' }
                    break
                }
            }
            if (-not $command) { continue }
            $as = $definition.Principal
            $machine = ($as.LogonType -eq 5) -or ($as.LogonType -eq 1) -or ($as.LogonType -eq 2) -or ($as.RunLevel -eq 1)
            $when = @(@($definition.Triggers) | ForEach-Object { if ($moments.ContainsKey([string]$_.Type)) { $moments[[string]$_.Type] } else { 'on a schedule' } } | Sort-Object -Unique)
            Add-Entry 'task' $task.Path 'scheduled task' $command $machine $(if ($as.UserId) { $as.UserId } elseif ($as.GroupId) { $as.GroupId } else { '' }) $(if ($when.Count) { $when -join ', ' } else { 'when asked' }) $null (Get-Home ([string]$as.UserId))
        }
    }
}
catch { $unread += 'tasks'; $script:rows += New-MetricRow 'task' 'unreadable' 'unreadable' ('the scheduled tasks are not read: ' + (Get-Clean $_.Exception.Message)) }
try {
    $keys = @(@('machine', 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run', $true, ''), @('once', 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce', $true, ''),
        @('machine32', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run', $true, ''), @('once32', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\RunOnce', $true, ''))
    foreach ($hive in @(Get-ChildItem 'Registry::HKEY_USERS' -ErrorAction SilentlyContinue)) {
        $sid = Split-Path -Leaf $hive.Name
        if ($sid -notmatch '^S-1-5-21-[\d-]+$') { continue }
        $name = if ($accounts.ContainsKey($sid)) { $accounts[$sid][0] } else { $sid }
        $keys += , @($name, "Registry::HKEY_USERS\$sid\Software\Microsoft\Windows\CurrentVersion\Run", $false, $name, $(if ($accounts.ContainsKey($sid)) { $accounts[$sid][1] } else { '' }))
        $keys += , @($name, "Registry::HKEY_USERS\$sid\Software\Microsoft\Windows\CurrentVersion\RunOnce", $false, $name, $(if ($accounts.ContainsKey($sid)) { $accounts[$sid][1] } else { '' }))
    }
    foreach ($key in $keys) {
        $item = Get-Item -LiteralPath $key[1] -ErrorAction SilentlyContinue
        if (-not $item) { continue }
        foreach ($value in @($item.GetValueNames() | Where-Object { $_ })) { Add-Entry 'run' ($key[0] + ':' + $value) 'run key' ([string]$item.GetValue($value, '', 'DoNotExpandEnvironmentNames')) $key[2] $key[3] 'at a sign-in' $null ([string]$key[4]) }
    }
}
catch { $unread += 'run keys'; $script:rows += New-MetricRow 'run' 'unreadable' 'unreadable' ('the Run keys are not read: ' + (Get-Clean $_.Exception.Message)) }
try {
    $shell = New-Object -ComObject WScript.Shell; $closed = @()
    $places = @(, @('all', [Environment]::GetFolderPath('CommonStartup'), $true, ''))
    foreach ($sid in $accounts.Keys) { $places += , @($accounts[$sid][0], ($accounts[$sid][1] + '\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup'), $false, $accounts[$sid][0], $accounts[$sid][1]) }
    foreach ($place in $places) {
        if (-not $place[1]) { continue }
        try { $files = @([IO.Directory]::GetFiles($place[1])) }
        catch [IO.DirectoryNotFoundException] { continue }
        catch { $closed += $place[0]; continue }
        foreach ($file in $files) {
            $name = Get-Leaf $file
            if ($name -eq 'desktop.ini') { continue }
            $command = '"' + $file + '"'
            if ($name -like '*.lnk') {
                $link = Read-Link $file
                # One an installer made names its program to Windows alone: its answer stands, unless it is a folder of whoever reads.
                if (-not $link[0]) { $asked = $shell.CreateShortcut($file); if ($asked.TargetPath -and -not $asked.TargetPath.ToLower().StartsWith(($env:USERPROFILE + '\').ToLower())) { $link = @($asked.TargetPath, $asked.Arguments) } }
                if ($link[0]) { $command = '"' + $link[0] + '" ' + $link[1] }
            }
            Add-Entry 'startup' ($place[0] + ':' + $name) 'startup folder' $command $place[2] $place[3] 'at a sign-in' $null ([string]$place[4])
        }
    }
    if ($closed.Count) { $unread += 'startup folders'; $script:rows += New-MetricRow 'startup' 'unreadable' 'unreadable' ('the Startup folder of ' + ($closed -join ', ') + ' is closed to ' + [Environment]::UserName) }
}
catch { $unread += 'startup folders'; $script:rows += New-MetricRow 'startup' 'unreadable' 'unreadable' ('the Startup folders are not read: ' + (Get-Clean $_.Exception.Message)) }
$winlogon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
foreach ($what in @('Shell', 'Userinit')) {
    $said = [string](Get-Registry $winlogon $what)
    if (-not $said) { continue }
    foreach ($program in @($said -split ',' | Where-Object { $_.Trim() })) { Add-Entry 'logon' $(if ($program.Trim() -eq @($said -split ',')[0].Trim()) { $what } else { "${what}:" + (Get-Clean $program) }) 'Winlogon' $program.Trim() $true '' 'at a sign-in' }
}
$hasher = [Security.Cryptography.SHA1]::Create()
foreach ($section in ($script:own.Keys | Sort-Object)) {
    $held = @($script:own[$section] | Sort-Object { $_[0] })
    $print = ([BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes((@($held | ForEach-Object { $_[0] + '=' + $_[1] }) -join "`n")))) -replace '-', '').Substring(0, 8).ToLower()
    $names = (@($held | ForEach-Object { $_[0] }) -join ', ')
    if ($names.Length -gt 3000) { $names = $names.Substring(0, 3000) + ' ...' }
    $many = if ($held.Count -eq 1) { '1 entry' } else { "$($held.Count) entries" }
    $script:rows += New-MetricRow "${section}:(in the Windows folder)" "$many, $print" 'autostart' ("kind=$section | what=(in the Windows folder) | program=$many of Windows' own folder, told apart by $print | through=- | account= | starts=- | for=- | is_there=yes | holder= | owner= | more_files=0 | detail=one row for all of them; when one comes, goes or has another program the value is another | names=$names")
}
$script:rows += New-MetricRow 'sections' 'service@2|task@2|run@2|startup@2|logon' 'summary' 'the sections this read is made of; @2: a path is the one of the account whose entry it is, and a service behind a wrapper names what it starts'
$script:rows += New-MetricRow 'autostart' $script:total 'summary' ("listed=" + @($script:rows | Where-Object { $_.metric_unit -eq 'autostart' -and $_.metric_item -notlike '*:(in the Windows folder)' }).Count +
    " | in_the_windows_folder=" + (@($script:own.Values | ForEach-Object { $_.Count }) | Measure-Object -Sum).Sum + " | warnings=$($script:warned) | accounts_whose_run_keys_were_read=" +
    @(Get-ChildItem 'Registry::HKEY_USERS' -ErrorAction SilentlyContinue | Where-Object { (Split-Path -Leaf $_.Name) -match '^S-1-5-21-[\d-]+$' }).Count +
    " | not_read=" + $(if ($unread.Count) { $unread -join ', ' } else { 'nothing' }) + " | account=" + [Environment]::UserName)
ConvertTo-Json -InputObject @($script:rows) -Depth 4 -Compress
