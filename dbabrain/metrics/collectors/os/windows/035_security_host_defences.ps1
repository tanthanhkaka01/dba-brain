$ErrorActionPreference = 'Stop'
# SECURITY_HOST_DEFENCES (Windows): what stands between this host and somebody who should not be on it, and whether it is on.
#
#   firewall:<profile>     domain, private, public: 'on' / 'off' as it is in force, a policy's word included
#   antivirus:<service>    Defender: 'on', 'off', or 'passive' beside another; every other one of HOST_AV_SERVICES that is installed: running or not
#   antivirus:WinDefend tamper protection   whether an administrator of this host, or a program run as one, can switch Defender off
#   way_in:<what>          Remote Desktop and who the firewall lets in to it, whether it asks who one is before it draws a desktop (NLA); SMB 1; whether SMB must be signed
#
# metric_value is what a change is told of. Always LOGGING: a firewall switched off by policy in an office is off for years, and which product
# guards a host is the estate's to say. The age of Defender's signatures is in its message: it changes every day.
function New-MetricRow($Item, $Value, $Unit, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = 'LOGGING'; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return $value }
    return $Default
}
# >>> what the firewall lets in
# One text in 032 and 035. The rules as Windows keeps them, one line a rule, on every version since 2008: Get-NetFirewallRule is not there
# before 2012. A policy's rules are a list of their own and count beside the host's, unless the policy says that the host's do not. A rule counts
# where it is switched on, is for what comes in, and is of a network in use. One bound to an app package (Cortana, a printer's app) is that app's
# alone though it names no port and no program, so it is left out; one with a condition that is not known here is never told as open.
function Get-Firewall($Given) {
    $policy = 'HKLM:\SOFTWARE\Policies\Microsoft\WindowsFirewall'
    try {
        if ($Given) { $used = @($Given.networks); $lines = @($Given.rules) }
        else {
            $used = @(); $lines = @(); $com = New-Object -ComObject HNetCfg.FwPolicy2
            foreach ($one in @(@('Domain', 1), @('Private', 2), @('Public', 4))) {
                if (-not ($com.CurrentProfileTypes -band $one[1])) { continue }
                $merge = $null; try { $merge = (Get-ItemProperty -Path "$policy\$($one[0])Profile" -Name AllowLocalPolicyMerge -ErrorAction Stop).AllowLocalPolicyMerge } catch { }
                $used += @{ name = $one[0]; on = [bool]$com.FirewallEnabled($one[1]); blocks = ($com.DefaultInboundAction($one[1]) -eq 0); shut = [bool]$com.BlockAllInboundTraffic($one[1]); own_rules = ($merge -ne 0) }
            }
            foreach ($from in @(@('host', 'HKLM:\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules'), @('policy', "$policy\FirewallRules"))) {
                if ($from[0] -eq 'policy' -and -not (Test-Path -LiteralPath $from[1])) { continue }
                $key = Get-Item -LiteralPath $from[1] -ErrorAction Stop
                foreach ($name in $key.GetValueNames()) {
                    $text = [string]$key.GetValue($name)
                    if ($text -match '\|Dir=In\|' -and $text -match '\|Active=TRUE\|') { $lines += @{ from = $from[0]; name = $name; text = $text } }
                }
            }
        }
        if (-not $used.Count) { throw 'Windows names no network in use' }
        $rules = @()
        foreach ($line in $lines) {
            $said = @{}
            foreach ($part in ([string]$line.text).Split('|')) {
                $at = $part.IndexOf('='); if ($at -lt 1) { continue }
                $word = $part.Substring(0, $at); if (-not $said.ContainsKey($word)) { $said[$word] = @() }
                $said[$word] += $part.Substring($at + 1)
            }
            if ("$($said['Dir'])" -ne 'In' -or "$($said['Active'])" -ne 'TRUE' -or $said.ContainsKey('AppPkgId') -or $said.ContainsKey('PFN')) { continue }
            if (-not @($used | Where-Object { (-not $said.ContainsKey('Profile') -or $said['Profile'] -contains $_.name) -and ($line.from -eq 'policy' -or $_.own_rules) }).Count) { continue }
            $narrowed = @($said.Keys | Where-Object { $_ -notmatch '^(Action|Active|Dir|Name|Desc|EmbedCtxt|Edge|Profile|Protocol|LPort\d*(_\d+)?|RA[46]2?|App|Svc)$' })
            $called = "$($said['Name'])"; if (-not $called -or $called.StartsWith('@')) { $called = [string]$line.name }
            $rules += @{ name = ($called -replace '[,=|;\s]+', ' ').Trim(); blocks = ("$($said['Action'])" -eq 'Block'); sure = (-not $narrowed.Count -and @('Allow', 'Block') -contains "$($said['Action'])")
                protocol = "$($said['Protocol'])"; ports = @($said.Keys | Where-Object { $_ -like 'LPort*' } | ForEach-Object { $said[$_] }); from = @($said.Keys | Where-Object { $_ -match '^RA[46]' } | Sort-Object | ForEach-Object { $said[$_] } | Select-Object -Unique)
                app = [Environment]::ExpandEnvironmentVariables("$($said['App'])"); service = "$($said['Svc'])" }
        }
        $state = if (@($used | Where-Object { -not $_.on }).Count) { 'off' } elseif (-not @($used | Where-Object { -not $_.shut }).Count) { 'shut' } else { 'on' }
        return @{ state = $state; open = (@($used | Where-Object { -not $_.blocks }).Count -gt 0); rules = $rules; why = '' }
    }
    catch { return @{ state = 'not read'; open = $false; rules = @(); why = $_.Exception.Message } }
}
function Get-LetIn($Firewall, $Proto, $Port, $GivenOut, $File, $Services) {
    # Who may reach this port, by the rules in force. $GivenOut: a port Windows gave out by itself; $File: the program's file, 'System' for the kernel.
    if ($Firewall.state -eq 'not read') { return 'not read' }
    if ($Firewall.state -eq 'off') { return 'every address: the firewall is off' }
    if ($Firewall.state -eq 'shut') { return 'nobody: the firewall takes nothing in' }
    $number = if ($Proto -eq 'udp') { '17' } else { '6' }; $every = [bool]$Firewall.open; $from = @(); $not = @(); $unsure = @(); $shut = $false
    foreach ($rule in $Firewall.rules) {
        if ($rule.protocol -and $rule.protocol -ne $number) { continue }
        $sure = $rule.sure; $hit = -not $rule.ports.Count
        foreach ($one in $rule.ports) {
            if ($one -match '^(\d+)(?:-(\d+))?$') { $low = [int]$Matches[1]; $high = if ($Matches[2]) { [int]$Matches[2] } else { $low }; if ($Port -ge $low -and $Port -le $high) { $hit = $true } }
            elseif ($one -eq 'RPC-EPMap') { if ($Port -eq 135) { $hit = $true } }
            elseif ($one -like 'IPHTTPS*' -or $one -like 'IPTLS*') { if ($Port -eq 443) { $hit = $true } }
            elseif ($one -like 'IPHTTPS*' -or $one -like 'IPTLS*') { if ($Port -eq 443) { $hit = $true } }
            elseif ($one -eq 'RPC') { if ($GivenOut) { $hit = $true; if (-not $rule.app -and -not $rule.service) { $sure = $false } } }
            elseif ($rule.app -or $rule.service) { $hit = $true; $sure = $false }
        }
        if (-not $hit) { continue }
        if ($rule.service) { if ($rule.service -eq '*') { if (-not @($Services).Count) { continue } } elseif (@($Services) -notcontains $rule.service) { continue } }
        if ($rule.app -and $rule.app -ne $File) {
            # A program whose folder Windows did not say: the same name may be the same program.
            if (-not $File -or $File -eq 'System' -or $File.Contains('\') -or $rule.app -notlike "*\$File") { continue }
            $sure = $false
        }
        if (-not $sure) { $unsure += $rule.name }
        elseif ($rule.blocks) { if ($rule.from.Count) { $not += $rule.from } else { $shut = $true } }
        elseif ($rule.from.Count) { $from += $rule.from }
        else { $every = $true }
    }
    if ($shut) { return 'nobody: a rule blocks it' }
    $few = { param($List) $List = @($List | ForEach-Object { ([string]$_) -replace '[,=|;\s]+', ' ' } | Select-Object -Unique); $text = (@($List | Select-Object -First 6) -join ' '); if ($List.Count -gt 6) { $text += " and $($List.Count - 6) more" }; $text }
    $answer = if ($every) { 'every address' } elseif ($from.Count) { 'from ' + (& $few $from) } elseif ($unsure.Count) { '' } else { 'nobody: no rule' }
    if ($not.Count -and ($every -or $from.Count)) { $answer += '; not from ' + (& $few $not) }
    if ($unsure.Count -and -not $every) { $answer = (@($answer, ('not sure: rule ' + (& $few @($unsure | ForEach-Object { "'$_'" })))) | Where-Object { $_ }) -join '; ' }
    return $answer
}
# <<< what the firewall lets in
function Get-Registry($Path, $Name) { try { return (Get-ItemProperty -Path $Path -Name $Name -ErrorAction Stop).$Name } catch { return $null } }
$rows = @(New-MetricRow 'sections' 'firewall|antivirus@2|way_in@2' 'summary' 'what this read is made of; @2: Tamper Protection, and the rules of the passwords, have rows of their own')
try {
    $policy = New-Object -ComObject HNetCfg.FwPolicy2
    foreach ($profile in @(@('domain', 1), @('private', 2), @('public', 4))) {
        $on = [bool]$policy.FirewallEnabled($profile[1])
        $blocks = ($policy.DefaultInboundAction($profile[1]) -eq 0)
        $used = (($policy.CurrentProfileTypes -band $profile[1]) -ne 0)
        $rows += New-MetricRow ("firewall:" + $profile[0]) $(if ($on) { 'on' } else { 'off' }) 'defence' ("kind=firewall | what=" + $profile[0] + " networks | state=" + $(if ($on) { 'on' } else { 'off' }) +
            " | in_use_now=" + $(if ($used) { 'yes' } else { 'no' }) + " | detail=" + $(if (-not $on) { 'every port that listens can be reached' } elseif ($blocks) { 'what no rule lets in is blocked' } else { 'what no rule blocks is let in' }))
    }
}
catch { $rows += New-MetricRow 'firewall' 'unreadable' 'unreadable' ('the firewall is not read: ' + $_.Exception.Message) }

$services = @{}; foreach ($service in (Get-Service)) { $services[$service.Name] = [string]$service.Status }
$defender = $null
if ($services.ContainsKey('WinDefend')) {
    try { $defender = Get-MpComputerStatus -ErrorAction Stop } catch { $defender = $null }
    if ($defender) {
        $mode = [string]$defender.AMRunningMode
        $state = if ($mode -match 'Passive|EDR') { 'passive' } elseif ($defender.RealTimeProtectionEnabled) { 'on' } else { 'off' }
        # A Defender that does not run answers 4294967295 days, the largest number there is: no age.
        $age = if ([long]$defender.AntivirusSignatureAge -lt 65535) { "signatures $($defender.AntivirusSignatureAge) day(s) old" } else { 'the age of its signatures is not known' }
        $rows += New-MetricRow 'antivirus:WinDefend' $state 'defence' ("kind=antivirus | what=Microsoft Defender | state=$state | detail=$age, mode " + $mode)
        $guarded = $defender.IsTamperProtected
        $state = if ($null -eq $guarded) { 'not in this Windows' } elseif ($guarded) { 'on' } else { 'off' }
        $rows += New-MetricRow 'antivirus:WinDefend tamper protection' $state 'defence' "kind=antivirus | what=Microsoft Defender, Tamper Protection | state=$state | detail=where it is off, one command of an administrator of this host switches Defender off or tells it what not to look at"
    }
    else {
        $state = if ($services['WinDefend'] -eq 'Running') { 'running' } else { 'not running' }
        $rows += New-MetricRow 'antivirus:WinDefend' $state 'defence' ("kind=antivirus | what=Microsoft Defender | state=$state | detail=its own status is not read on this version")
    }
}
$known = (Get-Setting 'HOST_AV_SERVICES' 'ekrn ERAAgent CSFalconService SentinelAgent SepMasterService McShield mfemms AVP bdservicehost EPSecurityService ntrtscan TmCCSF SAVService Sophos_Endpoint_Defense_Service cyserver ElasticEndpoint WRSVC fshoster MBAMService') -split '\s+'
foreach ($name in $known) {
    if (-not $name -or -not $services.ContainsKey($name)) { continue }
    $state = if ($services[$name] -eq 'Running') { 'running' } else { 'not running' }
    $rows += New-MetricRow "antivirus:$name" $state 'defence' ("kind=antivirus | what=$name | state=$state | detail=a service of HOST_AV_SERVICES")
}
if (-not @($rows | Where-Object { $_.metric_item -like 'antivirus:*' })) {
    $rows += New-MetricRow 'antivirus:none' 'none found' 'defence' 'kind=antivirus | what=none | state=none found | detail=neither Defender nor a service of HOST_AV_SERVICES is installed'
}

$server = 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'; $given = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services'
$denied = Get-Registry $given 'fDenyTSConnections'; if ($null -eq $denied) { $denied = Get-Registry $server 'fDenyTSConnections' }
$asks = Get-Registry $given 'UserAuthentication'; if ($null -eq $asks) { $asks = Get-Registry "$server\WinStations\RDP-Tcp" 'UserAuthentication' }
$state = if ($denied -eq 0) { 'on' } elseif ($null -eq $denied) { 'not set' } else { 'off' }
$port = Get-Registry "$server\WinStations\RDP-Tcp" 'PortNumber'; if (-not $port) { $port = 3389 }
$let = Get-LetIn (Get-Firewall $null) 'tcp' ([int]$port) $false "$env:windir\system32\svchost.exe" @('TermService')
$rows += New-MetricRow 'way_in:remote desktop' $state 'defence' "kind=way in | what=Remote Desktop | state=$state | let_in=$let | detail=port $port; the setting in force, a policy's before the host's"
$state = if ($asks -eq 1) { 'asked first' } elseif ($null -eq $asks) { 'not set' } else { 'not asked first' }
$rows += New-MetricRow 'way_in:remote desktop sign-in' $state 'defence' "kind=way in | what=Remote Desktop, who one is (NLA) | state=$state | detail=where it is not asked first, whoever reaches the port gets a session of the host's before signing in"
$old = $null; $signed = $null
try { $smb = Get-SmbServerConfiguration -ErrorAction Stop; $old = [bool]$smb.EnableSMB1Protocol; $signed = [bool]$smb.RequireSecuritySignature }
catch {
    $value = Get-Registry 'HKLM:\SYSTEM\CurrentControlSet\Services\LanmanServer\Parameters' 'SMB1'; if ($null -ne $value) { $old = ($value -ne 0) }
    $value = Get-Registry 'HKLM:\SYSTEM\CurrentControlSet\Services\LanmanServer\Parameters' 'RequireSecuritySignature'; if ($null -ne $value) { $signed = ($value -ne 0) }
}
$state = if ($null -eq $old) { 'not set' } elseif ($old) { 'on' } else { 'off' }
$rows += New-MetricRow 'way_in:smb 1' $state 'defence' "kind=way in | what=file sharing, SMB 1 | state=$state | detail=the version WannaCry came in by; nothing newer than Windows 2003 needs it"
$state = if ($null -eq $signed) { 'not set' } elseif ($signed) { 'required' } else { 'not required' }
$rows += New-MetricRow 'way_in:smb signing' $state 'defence' "kind=way in | what=file sharing, signed messages | state=$state | detail=where it is not required, somebody between two hosts can speak in a third one's name"
# The rules for the passwords of the accounts of this host. A domain's accounts follow the domain's, wherever they sign in. "net accounts" writes its
# words in Windows' language and its lines in one order: the fourth is the shortest password, then the history, the tries, how long one is locked and
# over how long the tries are counted; a word in place of a number is "never". NET_ACCOUNTS stands for its answer in the tests.
try {
    $said = if ($env:NET_ACCOUNTS) { @($env:NET_ACCOUNTS -split '\r?\n') } else { @(& net.exe accounts 2>$null) }
    $said = @($said | Where-Object { $_ -match ':\s*\S' } | ForEach-Object { ($_ -replace '^.*:\s*', '').Trim() })
    if ($said.Count -lt 8) { throw 'net accounts gave no list of the rules' }
    $number = { param($Text) $n = 0; if ([int]::TryParse($Text, [ref]$n)) { $n } else { 0 } }
    $length = & $number $said[3]; $tries = & $number $said[5]; $for = & $number $said[6]; $within = & $number $said[7]
    $state = if ($tries -le 0) { 'never locked' } else { "after $tries wrong passwords" }
    $lasts = if ($tries -le 0) { 'as many passwords can be tried as time allows' } elseif ($for -le 0) { "counted over $within min; locked until an administrator unlocks it" } else { "counted over $within min; locked for $for min" }
    $rows += New-MetricRow 'way_in:account lockout' $state 'defence' "kind=way in | what=an account of this host, wrong passwords | state=$state | detail=$lasts; the accounts of a domain follow the domain's rule"
    $state = if ($length -le 0) { 'none at all is taken' } else { "$length characters" }
    $rows += New-MetricRow 'way_in:password length' $state 'defence' "kind=way in | what=an account of this host, shortest password | state=$state | detail=asked when a password is set; the accounts of a domain follow the domain's rule"
}
catch { $rows += New-MetricRow 'way_in:account lockout' 'not read' 'defence' ('kind=way in | what=an account of this host, wrong passwords | state=not read | detail=' + (([string]$_.Exception.Message) -replace '[|\r\n]', ' ')) }
ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
