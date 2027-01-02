$ErrorActionPreference = 'Stop'
# SECURITY_ANALYSIS_SERVICES (Windows): who administers each SQL Server Analysis Services of this host.
#
#   admin:<instance>:<account>        a member of its server administrators' role: reads every cube and model of it, and gives rights on them
#   setting:<instance>:<what>         whether the host's Administrators, and the account of the service, are administrators of it without being a
#                                     member; whether it lets somebody in who does not say who he is; the port it states
#   analysis_services                 how many are installed here
#
# Its rights are its own: SQL Server's logins and roles say nothing of it, and no list of dbabrain named who holds it. The settings are read from
# its own file, msmdsrv.ini. The members are asked of the service with the client the host has - Microsoft's management library (AMO), else its
# OLE DB provider - as the account dbabrain signs in with, which has to be one of the administrators to be answered. A service that does
# not run, no client, no right: the section is one row 'unreadable' with the reason.
#
# Always LOGGING: an inventory. A host without the service has the count alone. Nothing is changed on it.
function New-MetricRow($Item, $Value, $Unit, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = 'LOGGING'; message = [string]$Message }
}
function Get-Clean($Text) { return (([string]$Text) -replace '[|\r\n\t]', ' ').Trim() }
function Get-Members($Source) {
    # The accounts of the role Administrators of the server, each @(name, SID), by the first client that is here.
    $why = @()
    try {
        $library = [Reflection.Assembly]::LoadWithPartialName('Microsoft.AnalysisServices')
        if (-not $library) { throw 'the management library (AMO) is not on this host' }
        $server = New-Object Microsoft.AnalysisServices.Server
        $server.Connect("Data Source=$Source;Connect Timeout=15")
        try { return @{ by = 'AMO'; members = @($server.Roles | Where-Object { $_.ID -eq 'Administrators' } | ForEach-Object { $_.Members } | ForEach-Object { , @([string]$_.Name, [string]$_.Sid) }) } }
        finally { $server.Disconnect() }
    }
    catch { $why += (Get-Clean $_.Exception.GetBaseException().Message) }
    try {
        $link = New-Object -ComObject ADODB.Connection; $link.ConnectionTimeout = 15; $link.CommandTimeout = 30
        $link.Open("Provider=MSOLAP;Data Source=$Source;Integrated Security=SSPI")
        try {
            $said = $link.Execute('SELECT * FROM $SYSTEM.DISCOVER_XML_METADATA'); $text = ''
            while (-not $said.EOF) { $text += [string]$said.Fields.Item(0).Value; $said.MoveNext() }
        }
        finally { $link.Close() }
        $found = @()
        foreach ($role in ([xml]$text).SelectNodes("/*[local-name()='Server']/*[local-name()='Roles']/*[local-name()='Role'][*[local-name()='ID']='Administrators']/*[local-name()='Members']/*[local-name()='Member']")) {
            $found += , @([string]$role.SelectSingleNode("*[local-name()='Name']").InnerText, [string]$(if ($role.SelectSingleNode("*[local-name()='Sid']")) { $role.SelectSingleNode("*[local-name()='Sid']").InnerText }))
        }
        return @{ by = 'OLE DB'; members = $found }
    }
    catch { $why += (Get-Clean $_.Exception.GetBaseException().Message) }
    throw ($why -join '; ')
}
$rows = @(); $installed = @()
foreach ($service in @(Get-WmiObject Win32_Service | Where-Object { $_.Name -eq 'MSSQLServerOLAPService' -or $_.Name -like 'MSOLAP$*' })) {
    $instance = if ($service.Name -like 'MSOLAP$*') { $service.Name.Substring(7) } else { 'default' }
    $installed += $instance
    $settings = $null
    try {
        if ([string]$service.PathName -notmatch '-s\s+"?([^"]+?)"?\s*$') { throw 'the service does not name the folder of its configuration' }
        [xml]$file = [IO.File]::ReadAllText((Join-Path $Matches[1] 'msmdsrv.ini')); $settings = $file.ConfigurationSettings
        $say = { param($What, $State, $Detail) New-MetricRow "setting:${instance}:$What" $State 'setting' "instance=$instance | kind=setting | what=$What | state=$State | detail=$Detail" }
        $rows += & $say "the host's Administrators" $(if ([string]$settings.Security.BuiltinAdminsAreServerAdmins -eq '1') { 'administrators' } else { 'no' }) 'every administrator of this host administers it, a member of its role or not (BuiltinAdminsAreServerAdmins)'
        $rows += & $say 'the account of the service' $(if ([string]$settings.Security.ServiceAccountIsServerAdmin -eq '1') { 'administrator' } else { 'no' }) (Get-Clean ('it runs as ' + $service.StartName + ' (ServiceAccountIsServerAdmin)'))
        $rows += & $say 'who does not say who he is' $(if ([string]$settings.Security.RequireClientAuthentication -eq '0') { 'let in' } else { 'refused' }) 'RequireClientAuthentication'
        $rows += & $say 'port' $(if ([string]$settings.Port -and [string]$settings.Port -ne '0') { [string]$settings.Port } else { 'its default' }) ("the service is " + $service.State + ', starts ' + $service.StartMode)
    }
    catch { $rows += New-MetricRow "setting:$instance" 'unreadable' 'unreadable' ("its settings are not read: " + (Get-Clean $_.Exception.GetBaseException().Message)) }
    try {
        if ($service.State -ne 'Running') { throw 'the service does not run, and only it can say who is in its role' }
        $answer = Get-Members $(if ($instance -eq 'default') { 'localhost' } else { "localhost\$instance" })
        foreach ($member in $answer.members) {
            $rows += New-MetricRow ("admin:${instance}:" + (Get-Clean $member[0])) 'administrator' 'administrator' ("instance=$instance | kind=administrator | what=" + (Get-Clean $member[0]) + " | state=administrator | detail=a member of its server administrators' role, by " + $answer.by + ' | sid=' + (Get-Clean $member[1]))
        }
        if (-not $answer.members.Count) { $rows += New-MetricRow "admin:${instance}:nobody" 'nobody' 'administrator' "instance=$instance | kind=administrator | what=nobody | state=nobody | detail=its role has no member, by $($answer.by): only the settings above make an administrator" }
    }
    catch { $rows += New-MetricRow "admin:$instance" 'unreadable' 'unreadable' ("who administers it is not read as $([Environment]::UserName): " + (Get-Clean $_.Exception.GetBaseException().Message)) }
}
$rows += New-MetricRow 'analysis_services' $installed.Count 'summary' ('installed=' + $(if ($installed.Count) { $installed -join ', ' } else { 'none' }) + ' | account=' + [Environment]::UserName)
ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
