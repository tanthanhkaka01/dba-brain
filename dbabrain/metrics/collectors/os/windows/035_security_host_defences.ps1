$ErrorActionPreference = 'Stop'
# SECURITY_HOST_DEFENCES (Windows): what stands between this host and somebody who should not be on it, and whether it is on.
#
#   firewall:<profile>     domain, private, public: 'on' / 'off' as it is in force, a policy's word included
#   antivirus:<service>    Defender: 'on', 'off', or 'passive' beside another; every other one of HOST_AV_SERVICES that is installed: running or not
#   way_in:<what>          Remote Desktop, whether it asks who one is before it draws a desktop (NLA); SMB 1; whether SMB must be signed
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
function Get-Registry($Path, $Name) { try { return (Get-ItemProperty -Path $Path -Name $Name -ErrorAction Stop).$Name } catch { return $null } }
$rows = @()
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
$rows += New-MetricRow 'way_in:remote desktop' $state 'defence' "kind=way in | what=Remote Desktop | state=$state | detail=the setting in force, a policy's before the host's"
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
ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
