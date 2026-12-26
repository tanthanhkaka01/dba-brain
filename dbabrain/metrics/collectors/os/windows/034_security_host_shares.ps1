$ErrorActionPreference = 'Stop'
# SECURITY_HOST_SHARES (Windows): the folders this host shares, and whether anybody on the network may write to them.
#
#   share:<name>   value: what the widest group may do through it - 'anyone writes', 'anyone reads', 'named accounts only'
#
# Two locks stand before a file: the share's and the folder's. What a group may do is what both let it, so 'anyone writes' is said only when
# both do. "Anyone" is a group that everybody with an account is in, or nobody had to be let into, by its SID in any language: Everyone, Anonymous,
# Guests, Users, Authenticated Users, Domain Users, Domain Guests (HOST_BROAD_SIDS names others; "*" stands for the domain's part). The folder is read
# at its root alone: a folder below it may have rights of its own.
#
# Windows' own shares (C$, ADMIN$, IPC$) are counted and not listed. Always LOGGING: an inventory, whose comparison is SECURITY_HOST_SHARES_CHANGE.
function New-MetricRow($Item, $Value, $Unit, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = 'LOGGING'; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return $value }
    return $Default
}
function Get-Clean($Text) { return (([string]$Text) -replace '[|\r\n\t]', ' ').Trim() }
$broad = @((Get-Setting 'HOST_BROAD_SIDS' 'S-1-1-0 S-1-5-7 S-1-5-11 S-1-5-32-545 S-1-5-32-546 S-1-5-21-*-513 S-1-5-21-*-514') -split '\s+' | Where-Object { $_ })
function Test-Broad($Sid) { foreach ($one in $broad) { if ($Sid -like $one) { return $true } }; return $false }
# Write data or append (0x2, 0x4), write generic or all generic; read data (0x1), read generic.
function Get-Reach($Mask) {
    $bits = [long]$Mask -band 0xFFFFFFFFL
    if (($bits -band 0x50000006L) -ne 0) { return 2 }
    if (($bits -band 0x80000001L) -ne 0) { return 1 }
    return 0
}
$words = @('nothing', 'read', 'write')
try {
    $all = @(Get-WmiObject Win32_Share)
    $shares = @($all | Where-Object { ([long]$_.Type -band 0x80000000L) -eq 0 -and ([long]$_.Type -band 0xFL) -eq 0 } | Sort-Object Name)
    $rows = @(); $open = 0
    foreach ($share in $shares) {
        $name = Get-Clean $share.Name
        $throughShare = 0; $throughFolder = 0; $sharers = @(); $holders = @(); $unread = @()
        try {
            $setting = Get-WmiObject Win32_LogicalShareSecuritySetting -Filter ("Name='" + ($share.Name -replace "\\", "\\" -replace "'", "\'") + "'")
            $list = @(); if ($setting) { $list = @($setting.GetSecurityDescriptor().Descriptor.DACL) } else { $unread += 'the share has no list of its own that WMI shows' }
            foreach ($entry in $list) {
                if (-not $entry -or $entry.AceType -ne 0) { continue }
                $reach = Get-Reach $entry.AccessMask
                $who = if ($entry.Trustee.Domain) { $entry.Trustee.Domain + '\' + $entry.Trustee.Name } else { [string]$entry.Trustee.Name }
                $sharers += (Get-Clean $who) + ' ' + $words[$reach]
                if ((Test-Broad $entry.Trustee.SIDString) -and $reach -gt $throughShare) { $throughShare = $reach }
            }
        }
        catch { $unread += 'the share: ' + $_.Exception.Message }
        try {
            foreach ($entry in (Get-Acl -LiteralPath $share.Path).Access) {
                if ($entry.AccessControlType -ne 'Allow') { continue }
                $sid = try { $entry.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } catch { [string]$entry.IdentityReference }
                if (-not (Test-Broad $sid)) { continue }
                $reach = Get-Reach ([int]$entry.FileSystemRights)
                $holders += (Get-Clean $entry.IdentityReference) + ' ' + $words[$reach]
                if ($reach -gt $throughFolder) { $throughFolder = $reach }
            }
        }
        catch { $unread += 'the folder: ' + $_.Exception.Message }
        $both = [math]::Min($throughShare, $throughFolder)
        if ($unread.Count -gt 0) { $value = 'not read' }
        elseif ($both -eq 2) { $value = 'anyone writes'; $open++ }
        elseif ($both -eq 1) { $value = 'anyone reads' }
        else { $value = 'named accounts only' }
        $rows += New-MetricRow "share:$name" $value 'share' ("kind=Windows share | share=$name | path=" + (Get-Clean $share.Path) + " | through_the_share=" + (@($sharers | Select-Object -Unique) -join '; ') +
            " | anyone_in_the_folder=" + (@($holders | Select-Object -Unique) -join '; ') + $(if ($unread.Count -gt 0) { ' | not_read=' + (Get-Clean ($unread -join '; ')) } else { '' }))
    }
    $rows += New-MetricRow 'shares' $shares.Count 'summary' ("anyone_writes=$open | windows_own_not_listed=" + ($all.Count - $shares.Count) + " | account=" + [Environment]::UserName)
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'share' 'unreadable' 'unreadable' $_.Exception.Message)) -Depth 4 -Compress
}
