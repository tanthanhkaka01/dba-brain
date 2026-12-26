$ErrorActionPreference = 'Stop'
# SECURITY_HOST_LISTENERS (Windows): which ports this host listens on, on which addresses, held by which service.
#
# OS_TCP_PORT_STATUS asks whether the ports somebody named answer; a port nobody named was seen by nothing. Rows:
#
#   listen:<proto>:<port>       one a port below the range Windows gives out by itself. The value is the widest scope it is
#                               bound to: any (every address), address (some of them) or loopback (this host alone)
#   dynamic:<proto>:<program>   the ports inside that range (netsh: 49152 and up unless somebody changed it), one row a
#                               program: RPC takes another number at each start, and a row a number would be news every time.
#                               A second such port of the same program is not told apart; its number is in the message
#   owner:<proto>:<port>        the program again, on a row of its own, for the comparison of two reads
#
# The program is the service's own name where the process runs one service, else the process's name; "System" is the
# kernel, which answers for file sharing, WinRM and every web address reserved in http.sys.
#
# netstat -ano, on every version: Get-NetTCPConnection is not there before 2012, and one way of reading gives one list. Its words are
# translated on a localized Windows, so a listening TCP socket is told by its remote end, 0.0.0.0:0 or [::]:0.
#
# Listening is not reachable: a firewall may still refuse the caller, and that is not read here. UDP has no listening state: a socket
# bound to a port below the range is listed, one inside it is a client's and is counted only.
#
# Always LOGGING: an inventory. The comparison of two reads is SECURITY_HOST_LISTENERS_CHANGE. A process id is in no row: it changes with a
# restart. LISTENERS_FIXTURE names a file that stands for the commands in the tests; nothing sets it on a host.
function New-MetricRow($Item, $Value, $Unit, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = 'LOGGING'; message = [string]$Message }
}
function Get-Range($Lines) {
    # "Start Port : 49152 / Number of Ports : 16384", in whatever language: the two numbers.
    $numbers = @($Lines | ForEach-Object { if ($_ -match ':\s*(\d+)\s*$') { [int]$Matches[1] } })
    if ($numbers.Count -ge 2) { return @($numbers[0], ($numbers[0] + $numbers[1] - 1), 'netsh') }
    return @(49152, 65535, 'the default: netsh gave no range')
}
try {
    if ($env:LISTENERS_FIXTURE) {
        $given = Get-Content -Raw -Path $env:LISTENERS_FIXTURE | ConvertFrom-Json
        $lines = @($given.netstat); $services = @($given.services); $processes = @($given.processes)
        $ranges = @{ tcp = (Get-Range @($given.range)); udp = (Get-Range @($given.range)) }
    }
    else {
        $lines = @(& netstat.exe -ano)
        $services = @(Get-WmiObject Win32_Service -Filter "State='Running'" | Select-Object Name, ProcessId)
        $processes = @(Get-WmiObject Win32_Process | Select-Object Name, ProcessId)
        $ranges = @{ tcp = (Get-Range @(& netsh.exe int ipv4 show dynamicport tcp)); udp = (Get-Range @(& netsh.exe int ipv4 show dynamicport udp)) }
    }
    $names = @{}; foreach ($process in $processes) { $names[[string]$process.ProcessId] = ([string]$process.Name) -replace '\.exe$', '' }
    $of = @{}
    foreach ($service in $services) {
        $id = [string]$service.ProcessId
        if (-not $of.ContainsKey($id)) { $of[$id] = @() }
        $of[$id] += [string]$service.Name
    }

    $order = @(); $held = @{}; $clients = 0
    foreach ($line in $lines) {
        $part = @(([string]$line).Trim() -split '\s+')
        $proto = $part[0].ToLower()
        if ($proto -eq 'tcp') {
            if ($part.Count -lt 4 -or @('0.0.0.0:0', '[::]:0') -notcontains $part[2]) { continue }
        }
        elseif ($proto -ne 'udp' -or $part.Count -lt 4) { continue }
        if ($part[1] -notmatch '^(.*):(\d+)$') { continue }
        $address = ($Matches[1] -replace '[\[\]]', '') -replace '%.*$', ''
        $port = [int]$Matches[2]
        $id = $part[-1]
        $running = @(); if ($of.ContainsKey($id)) { $running = @($of[$id] | Sort-Object) }
        if ($id -eq '4') { $program = 'System' }
        elseif ($running.Count -eq 1) { $program = $running[0] }
        elseif ($names.ContainsKey($id)) { $program = $names[$id] }
        else { $program = '' }
        if ($address -eq '0.0.0.0' -or $address -eq '::') { $scope = 'any' }
        elseif ($address -like '127.*' -or $address -eq '::1') { $scope = 'loopback' }
        else { $scope = 'address' }
        $range = $ranges[$proto]
        $inside = ($port -ge $range[0] -and $port -le $range[1])
        if ($inside -and $proto -eq 'udp') { $clients++; continue }
        $name = if ($inside) { if ($program) { $program } else { 'a process that has ended' } } else { $port }
        $key = if ($inside) { "dynamic:${proto}:$name" } else { "listen:${proto}:$name" }
        if (-not $held.ContainsKey($key)) {
            $order += $key
            $held[$key] = @{ proto = $proto; port = $port; inside = $inside; scope = $scope; addresses = @(); ports = @(); programs = @(); services = @() }
        }
        $row = $held[$key]
        if ($scope -eq 'any' -or ($scope -eq 'address' -and $row.scope -eq 'loopback')) { $row.scope = $scope }
        if ($row.addresses -notcontains $address) { $row.addresses += $address }
        if ($row.ports -notcontains $port) { $row.ports += $port }
        if ($program -and $row.programs -notcontains $program) { $row.programs += $program }
        if ($running.Count -gt 1) { foreach ($one in $running) { if ($row.services -notcontains $one) { $row.services += $one } } }
    }

    $rows = @(); $owners = @(); $any = 0
    foreach ($key in ($order | Sort-Object { if ($held[$_].inside) { 1 } else { 0 } }, { $held[$_].proto }, { $held[$_].port })) {
        $row = $held[$key]
        if ($row.scope -eq 'any') { $any++ }
        $program = if ($row.programs) { (@($row.programs | Sort-Object) -join ' ') } else { 'not read' }
        $shared = if ($row.services) { ', services=' + (@($row.services | Sort-Object) -join ' ') } else { '' }
        $rows += New-MetricRow $key $row.scope 'listener' ("protocol=" + $row.proto + ", port=" + (@($row.ports | Sort-Object) -join ' ') +
            ", scope=" + $row.scope + ", program=" + $program + ", addresses=" + ($row.addresses -join ' ') + $shared)
        if (-not $row.inside -and $row.programs) {
            $owners += New-MetricRow ("owner:" + $row.proto + ":" + $row.port) $program 'owner' ("the program that holds " + $row.proto + ":" + $row.port)
        }
    }
    if (-not $rows) { throw 'netstat -ano listed no listening port, which no Windows host is without: its output was not understood' }
    $rows += $owners
    $range = $ranges['tcp']
    $rows += New-MetricRow 'listeners' ($order.Count) 'summary' ("on_every_address=$any, dynamic_range=" + $range[0] + "-" + $range[1] +
        ", range_from=" + $range[2] + ", udp_client_sockets_not_listed=$clients, read_by=netstat, account=" + [Environment]::UserName)
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'listen' 'unreadable' 'unreadable' $_.Exception.Message)) -Depth 4 -Compress
}
