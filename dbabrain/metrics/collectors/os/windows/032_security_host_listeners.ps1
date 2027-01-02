$ErrorActionPreference = 'Stop'
# SECURITY_HOST_LISTENERS (Windows): which ports this host listens on, on which addresses, held by which service.
#
# OS_TCP_PORT_STATUS asks whether the ports somebody named answer; a port nobody named was seen by nothing. Rows:
#
#   listen:<proto>:<port>       one a port below the range Windows gives out by itself. The value is the widest scope it is
#                               bound to: any (every address), address (some of them) or loopback (this host alone)
#   dynamic:<proto>:<program>:<scope>   the ports inside that range (netsh: 49152 and up unless somebody changed it), one row a
#                               program and scope: RPC takes another number at each start, and a row a number would be news every
#                               time. A second such port of the same program and scope is not told apart; its number is in the message
#   owner:<proto>:<port>        the program again, on a row of its own, for the comparison of two reads
#
# The program is the service's own name where the process runs one service, else the process's name; "System" is the
# kernel, which answers for file sharing, WinRM and every web address reserved in http.sys.
#
# netstat -ano, on every version: Get-NetTCPConnection is not there before 2012, and one way of reading gives one list. Its words are
# translated on a localized Windows, so a listening TCP socket is told by its remote end, 0.0.0.0:0 or [::]:0.
#
# Listening is not reachable: let_in= in the message says who the rules of Windows' own firewall let in to the port. What they say is no part of
# the value: a rule changed is no port opened. A firewall on the way is not read here. UDP has no listening state: a socket bound to a port
# below the range is listed, one inside it is a client's and is counted only.
#
# Always LOGGING: an inventory. The comparison of two reads is SECURITY_HOST_LISTENERS_CHANGE. A process id is in no row: it changes with a
# restart. LISTENERS_FIXTURE names a file that stands for the commands in the tests; nothing sets it on a host.
function New-MetricRow($Item, $Value, $Unit, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = 'LOGGING'; message = [string]$Message }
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
function Get-Width($Answer) { if ($Answer -like 'every*') { 4 } elseif ($Answer -like 'from*') { 3 } elseif ($Answer -like 'not*') { 2 } else { 1 } }
function Get-Range($Lines) {
    # "Start Port : 49152 / Number of Ports : 16384", in whatever language: the two numbers.
    $numbers = @($Lines | ForEach-Object { if ($_ -match ':\s*(\d+)\s*$') { [int]$Matches[1] } })
    if ($numbers.Count -ge 2) { return @($numbers[0], ($numbers[0] + $numbers[1] - 1), 'netsh') }
    return @(49152, 65535, 'the default: netsh gave no range')
}
try {
    if ($env:LISTENERS_FIXTURE) {
        $given = Get-Content -Raw -Path $env:LISTENERS_FIXTURE | ConvertFrom-Json
        $lines = @($given.netstat); $services = @($given.services); $processes = @($given.processes); $firewall = Get-Firewall $given.firewall
        $ranges = @{ tcp = (Get-Range @($given.range)); udp = (Get-Range @($given.range)) }
    }
    else {
        $lines = @(& netstat.exe -ano)
        $services = @(Get-WmiObject Win32_Service -Filter "State='Running'" | Select-Object Name, ProcessId)
        $processes = @(Get-WmiObject Win32_Process | Select-Object Name, ProcessId, ParentProcessId, ExecutablePath); $firewall = Get-Firewall $null
        $ranges = @{ tcp = (Get-Range @(& netsh.exe int ipv4 show dynamicport tcp)); udp = (Get-Range @(& netsh.exe int ipv4 show dynamicport udp)) }
    }
    $names = @{}; $files = @{ '4' = 'System' }
    foreach ($process in $processes) {
        $names[[string]$process.ProcessId] = ([string]$process.Name) -replace '\.exe$', ''
        if ([string]$process.ProcessId -ne '4') { $files[[string]$process.ProcessId] = if ($process.ExecutablePath) { [string]$process.ExecutablePath } else { [string]$process.Name } }
    }
    $of = @{}
    foreach ($service in $services) {
        $id = [string]$service.ProcessId
        if (-not $of.ContainsKey($id)) { $of[$id] = @() }
        $of[$id] += [string]$service.Name
    }

    # A runtime's name says nothing of what runs in it: five ports of one host were "python". The service that started it does, however many programs
    # stand between - not one of Windows' own that share a process (what is opened at the desktop hangs under those), the task scheduler apart;
    # without one, the folder of the runtime itself. No command line is read: it can hold a password.
    $runtimes = @('python', 'pythonw', 'py', 'node', 'java', 'javaw', 'dotnet', 'php', 'php-cgi', 'ruby', 'perl', 'powershell', 'pwsh')
    $by = @{}; foreach ($process in $processes) { $by[[string]$process.ProcessId] = $process }
    function Get-Place($Id) {
        $one = $by[$Id]
        for ($up = 0; $one -and $up -lt 6; $up++) {
            $parent = [string]$one.ParentProcessId; if (-not $parent -or $parent -eq [string]$one.ProcessId) { break }
            if ($of.ContainsKey($parent)) {
                $held_by = @($of[$parent]); $carrier = if ($by[$parent]) { [string]$by[$parent].Name } else { '' }
                if ($held_by.Count -eq 1 -and ($carrier -ne 'svchost.exe' -or $held_by[0] -eq 'Schedule')) { return 'of the service ' + $held_by[0] }
                break
            }
            $one = $by[$parent]
        }
        $path = [string]$by[$Id].ExecutablePath; $at = $path.LastIndexOf('\'); if ($at -gt 2) { return 'in ' + $path.Substring(0, $at) }
        return ''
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
        $key = if ($inside) { "dynamic:${proto}:${name}:$scope" } else { "listen:${proto}:$name" }
        if (-not $held.ContainsKey($key)) {
            $order += $key
            $held[$key] = @{ proto = $proto; port = $port; inside = $inside; scope = $scope; addresses = @(); ports = @(); programs = @(); places = @{}; services = @(); let_in = @{} }
        }
        $row = $held[$key]
        if ($scope -eq 'any' -or ($scope -eq 'address' -and $row.scope -eq 'loopback')) { $row.scope = $scope }
        if ($row.addresses -notcontains $address) { $row.addresses += $address }
        if ($row.ports -notcontains $port) { $row.ports += $port }
        if ($scope -ne 'loopback') {
            # Two programs may hold one port, each let in by rules of its own: the wider answer is the port's.
            $answer = Get-LetIn $firewall $proto $port $inside $files[$id] $running
            if (-not $row.let_in.ContainsKey($port) -or (Get-Width $answer) -gt (Get-Width $row.let_in[$port])) { $row.let_in[$port] = $answer }
        }
        if ($program -and $row.programs -notcontains $program) { $row.programs += $program }
        if ($program -and $runtimes -contains $program) { $place = (Get-Place $id) -replace '[,|]', ' '; if ($place) { $row.places[$place] = $program } }
        if ($running.Count -gt 1) { foreach ($one in $running) { if ($row.services -notcontains $one) { $row.services += $one } } }
    }

    $rows = @(); $owners = @(); $any = 0; $reached = 0
    foreach ($key in ($order | Sort-Object { if ($held[$_].inside) { 1 } else { 0 } }, { $held[$_].proto }, { $held[$_].port })) {
        $row = $held[$key]
        if ($row.scope -eq 'any') { $any++ }
        $program = if ($row.programs) { (@($row.programs | Sort-Object) -join ' ') } else { 'not read' }
        $shared = if ($row.services) { ', services=' + (@($row.services | Sort-Object) -join ' ') } else { '' }
        $said = @($row.let_in.Values | Select-Object -Unique)
        $let = if (-not $said.Count) { 'this host alone' } elseif ($said.Count -eq 1) { $said[0] } else { (@($row.let_in.Keys | Sort-Object | ForEach-Object { "${_}: " + $row.let_in[$_] }) -join '; ') }
        if (@($said | Where-Object { $_ -like 'every address*' }).Count) { $reached++ }
        $rows += New-MetricRow $key $row.scope 'listener' ("protocol=" + $row.proto + ", port=" + (@($row.ports | Sort-Object) -join ' ') +
            ", scope=" + $row.scope + ", let_in=" + $let + ", program=" + $program + $(if ($row.places.Count) { ' ' + (@($row.places.Keys | Sort-Object | Select-Object -First 3) -join ' and ') }) + ", addresses=" + ($row.addresses -join ' ') + $shared)
        if (-not $row.inside -and $row.programs) {
            $owners += New-MetricRow ("owner:" + $row.proto + ":" + $row.port) $program 'owner' ("the program that holds " + $row.proto + ":" + $row.port)
        }
    }
    if (-not $rows) { throw 'netstat -ano listed no listening port, which no Windows host is without: its output was not understood' }
    $rows += $owners
    $range = $ranges['tcp']
    $rows += New-MetricRow 'sections' 'listen|dynamic@2|owner' 'summary' 'what this read is made of; @2: one row a program and scope, not a program'
    $rows += New-MetricRow 'listeners' ($order.Count) 'summary' ("on_every_address=$any, let_in_from_every_address=$reached, firewall=$($firewall.state), firewall_not_read=" + (([string]$firewall.why) -replace '[,=|\r\n]+', ' ') + ", dynamic_range=" + $range[0] + "-" + $range[1] +
        ", range_from=" + $range[2] + ", udp_client_sockets_not_listed=$clients, read_by=netstat, account=" + [Environment]::UserName)
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'listen' 'unreadable' 'unreadable' $_.Exception.Message)) -Depth 4 -Compress
}
