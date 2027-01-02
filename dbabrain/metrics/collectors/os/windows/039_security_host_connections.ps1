$ErrorActionPreference = 'Stop'
# SECURITY_HOST_CONNECTIONS (Windows): where this host calls out to, and which program does.
#
#   public:<program>:<address>:<port>   the connections this host opened to an address that is no private one: the internet, or another site
#   private:<program>:<port>            those it opened to private addresses on that port: how many, to how many hosts, the first of them named
#   connections                         how many it opened and how many it took, and which addresses are watched
#
# SECURITY_HOST_LISTENERS says where a host can be reached. A program that calls out opens no port, and nothing saw it. A connection is this
# host's own when its local port is none the host listens on; those it took are its listeners' and are counted only, and so are those to
# itself. Read with netstat -ano, whose words are translated on a localized Windows: a listener is told by its remote end (0.0.0.0:0, [::]:0),
# every other TCP row is a connection whatever its state - one that is only being tried is a call all the same.
#
# Graded - WARNING: a connection to an address HOST_WATCHED_ADDRESSES names (addresses, and IPv4 networks as 203.0.113.0/24, parted by spaces
# or commas; the word none, as shipped, for nobody). Every other row is LOGGING: where a server may call is the estate's to say. What is read is this moment's: a
# call that began and ended between two reads is in none. The program is the service's own name where its process runs one service, else the
# process's name; one that has just ended is still listed for a minute or two, with no program left to name. A process id is in no row. CONNECTIONS_FIXTURE names a file that stands for the commands in the tests; nothing sets it on a host.
function New-MetricRow($Item, $Value, $Unit, $Message, $Status = 'LOGGING') {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = $Status; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return $value }
    return $Default
}
function Get-Number($Address) {
    # An IPv4 address as one number; $null for anything else.
    if ($Address -notmatch '^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$') { return $null }
    return [int64]$Matches[1] * 16777216 + [int64]$Matches[2] * 65536 + [int64]$Matches[3] * 256 + [int64]$Matches[4]
}
function Test-Inside($Address, $Network) {
    # Is the address the one named, or inside the IPv4 network named as a.b.c.d/n?
    if ($Network -notmatch '^(.+)/(\d{1,2})$') { return ($Address -eq $Network) }
    $one = Get-Number $Address; $base = Get-Number $Matches[1]; $bits = [int]$Matches[2]
    if ($null -eq $one -or $null -eq $base -or $bits -gt 32) { return $false }
    $size = [int64][Math]::Pow(2, 32 - $bits)
    return ([Math]::Floor($one / $size) -eq [Math]::Floor($base / $size))
}
function Get-Reach($Address) {
    # 'itself', 'private' or 'public': 10/8, 172.16/12, 192.168/16, 169.254/16 and 100.64/10 are private, fc00::/7 and fe80::/10 too.
    if ($Address -like '127.*' -or $Address -eq '::1') { return 'itself' }
    foreach ($network in @('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16', '100.64.0.0/10')) { if (Test-Inside $Address $network) { return 'private' } }
    if ($Address -match '^(fc|fd|fe[89ab])') { return 'private' }
    return 'public'
}
try {
    if ($env:CONNECTIONS_FIXTURE) {
        $given = Get-Content -Raw -Path $env:CONNECTIONS_FIXTURE | ConvertFrom-Json
        $lines = @($given.netstat); $services = @($given.services); $processes = @($given.processes)
    }
    else {
        $lines = @(& netstat.exe -ano)
        $services = @(Get-WmiObject Win32_Service -Filter "State='Running'" | Select-Object Name, ProcessId)
        $processes = @(Get-WmiObject Win32_Process | Select-Object Name, ProcessId)
    }
    $watched = @((Get-Setting 'HOST_WATCHED_ADDRESSES' 'none') -split '[\s,]+' | Where-Object { $_ -and $_ -ne 'none' } | ForEach-Object { $_.ToLower() })
    $names = @{}; foreach ($process in $processes) { $names[[string]$process.ProcessId] = ([string]$process.Name) -replace '\.exe$', '' }
    $of = @{}
    foreach ($service in $services) {
        $id = [string]$service.ProcessId
        if (-not $of.ContainsKey($id)) { $of[$id] = @() }
        $of[$id] += [string]$service.Name
    }
    $listening = @{}; $own = @{}; $calls = @()
    foreach ($line in $lines) {
        $part = @(([string]$line).Trim() -split '\s+')
        if ($part[0] -ne 'TCP' -or $part.Count -lt 4) { continue }
        if ($part[1] -notmatch '^(.*):(\d+)$') { continue }
        $local = (($Matches[1] -replace '[\[\]]', '') -replace '%.*$', '').ToLower(); $port = [int]$Matches[2]
        if (@('0.0.0.0:0', '[::]:0') -contains $part[2]) { $listening[$port] = $true; continue }
        if ($part[2] -notmatch '^(.*):(\d+)$') { continue }
        $own[$local] = $true
        $calls += , @($port, ((($Matches[1] -replace '[\[\]]', '') -replace '%.*$', '').ToLower() -replace '^::ffff:(?=\d+\.)', ''), [int]$Matches[2], $part[-1])
    }
    if (-not $listening.Count) { throw 'netstat -ano listed no listening port, which no Windows host is without: its output was not understood' }
    $public = @{}; $private = @{}; $opened = 0; $taken = 0; $itself = 0
    foreach ($call in $calls) {
        if ($listening.ContainsKey($call[0])) { $taken++; continue }
        $address = $call[1]; $reach = Get-Reach $address
        if ($reach -eq 'itself' -or $own.ContainsKey($address)) { $itself++; continue }
        $opened++
        $id = [string]$call[3]; $running = @(); if ($of.ContainsKey($id)) { $running = @($of[$id] | Sort-Object) }
        $program = if ($id -eq '4') { 'System' } elseif ($id -eq '0') { 'a connection just ended' } elseif ($running.Count -eq 1) { $running[0] } elseif ($names.ContainsKey($id)) { $names[$id] } else { 'a process that has ended' }
        $key = if ($reach -eq 'public') { "public:${program}:${address}:$($call[2])" } else { "private:${program}:$($call[2])" }
        $held = if ($reach -eq 'public') { $public } else { $private }
        if (-not $held.ContainsKey($key)) { $held[$key] = @{ program = $program; port = $call[2]; count = 0; addresses = @(); services = @() } }
        $row = $held[$key]; $row.count++
        if ($row.addresses -notcontains $address) { $row.addresses += $address }
        if ($running.Count -gt 1) { foreach ($one in $running) { if ($row.services -notcontains $one) { $row.services += $one } } }
    }
    $rows = @(); $seen = 0
    foreach ($kind in @('public', 'private')) {
        $held = if ($kind -eq 'public') { $public } else { $private }
        foreach ($key in ($held.Keys | Sort-Object)) {
            $row = $held[$key]
            $named = @($row.addresses | Where-Object { $address = $_; @($watched | Where-Object { Test-Inside $address $_ }).Count })
            $status = 'LOGGING'; $detail = if ($kind -eq 'public') { 'an address outside the private ranges' } else { 'private addresses' }
            if ($named.Count) { $status = 'WARNING'; $seen++; $detail = 'an address HOST_WATCHED_ADDRESSES names: find the program and what started it, before anything else on this host' }
            $shared = if ($row.services) { ' | services=' + (@($row.services | Sort-Object) -join ' ') } else { '' }
            $to = (@($row.addresses | Sort-Object | Select-Object -First 8) -join ' ') + $(if ($row.addresses.Count -gt 8) { " and $($row.addresses.Count - 8) more" } else { '' })
            $rows += New-MetricRow $key $row.count 'connections' ("kind=$kind | program=$($row.program)$shared | to=$to | port=$($row.port) | connections=$($row.count) | hosts=$($row.addresses.Count) | watched=" +
                $(if ($named.Count) { $named -join ' ' } else { 'no' }) + " | detail=$detail") $status
        }
    }
    $rows += New-MetricRow 'connections' $opened 'summary' ("opened=$opened | taken=$taken | to_itself=$itself | public_addresses=" + @($public.Values | ForEach-Object { $_.addresses } | Sort-Object -Unique).Count +
        " | watched=" + $(if ($watched.Count) { $watched -join ' ' } else { 'none named' }) + " | watched_seen=$seen | read_by=netstat | account=" + [Environment]::UserName)
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @(, (New-MetricRow 'connections' 'unreadable' 'unreadable' ('where this host calls is not read: ' + $_.Exception.Message))) -Depth 4 -Compress
}
