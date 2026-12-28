$ErrorActionPreference = 'Stop'
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}

# Probe order is the whole point of this collector, so it is stated once here.
#
# The check used to test 127.0.0.1 only, which cannot tell "nothing is listening" from "listening,
# but bound to the address clients do not use". Both answers read CLOSED, and on a front door only
# one of them is an outage. So the NIC address is probed first (DBABRAIN_TARGET_HOST, injected from
# the inventory) and loopback is the fallback that *explains* a failure rather than causing one:
#
#   host open                  -> OPEN           OK        clients can reach it
#   host closed, loopback open -> LOOPBACK_ONLY  WARNING   serving, but not where clients knock
#   both closed                -> CLOSED         CRITICAL  nothing is listening
#
# LOOPBACK_ONLY is deliberately not CRITICAL: a service intentionally bound to loopback (a local
# agent, a tunnelled port) is configured that way, not broken, and turning that into a 🚨 on every
# such host is how a real CLOSED gets ignored.
function Test-PortOn($TargetHost, $Port) {
    try { return [bool](Test-NetConnection -ComputerName $TargetHost -Port $Port -InformationLevel Quiet -WarningAction SilentlyContinue) }
    catch { return $false }
}

# TCP says a socket accepted the connection. It does not say the listener is serving: an AOS that
# accepts on 443 and answers 503 to every request is indistinguishable from a healthy one at this
# layer. `443/https` adds a TLS handshake and one GET; `443/tls` stops after the handshake.
#
# A failure here is WARNING, never CRITICAL, and that is on purpose. TCP is the signal this metric
# has always been right about; TLS and HTTP bring their own ways to fail that have nothing to do
# with the service being down (client-certificate requirements, SNI, a proxy in the path, a
# protocol floor the collector host does not offer). Raise it once a given endpoint has proven the
# probe is reliable against it.
#
# The request is written down the same TLS stream by hand rather than through Invoke-WebRequest:
# `-SkipCertificateCheck` is PowerShell 6+, these hosts run Windows PowerShell 5.1, and the whole
# point of the probe is that a self-signed or expired certificate must not stop it from reporting
# what the listener answered. One connection, no cmdlet, no global certificate policy to restore.
#
# PostgreSQL and MySQL do not speak TLS at once: a client asks for it inside their own protocol first. Such a port read `tls_failed`,
# whatever certificate it had. So a port that does not answer TLS is asked who it is, on a new connection: MySQL greets by itself (a
# packet whose fifth byte is 10), PostgreSQL answers its 8-byte SSLRequest with one letter, S for yes and N for no. The stream given
# back is the one the handshake goes on over.
#
# Which versions of TLS are offered is said, never left to PowerShell 5.1: by itself it offers SSL 3 and TLS 1.0, and a listener that
# takes 1.2 and later alone read `tls_failed`. TLS 1.3 only where Windows has it (Server 2022, 11): elsewhere asking for it is an error.
$tlsVersions = 0
foreach ($name in 'Tls', 'Tls11', 'Tls12') { if ([Enum]::GetNames([System.Security.Authentication.SslProtocols]) -contains $name) { $tlsVersions = $tlsVersions -bor [int][System.Security.Authentication.SslProtocols]$name } }
if ([Environment]::OSVersion.Version.Build -ge 20348 -and [Enum]::GetNames([System.Security.Authentication.SslProtocols]) -contains 'Tls13') { $tlsVersions = $tlsVersions -bor 12288 }
function Read-Bytes($Stream, $Count) {
    $buffer = New-Object byte[] $Count
    $got = 0
    while ($got -lt $Count) {
        $n = $Stream.Read($buffer, $got, $Count - $got)
        if ($n -le 0) { break }
        $got += $n
    }
    return ,$buffer[0..([Math]::Max($got, 1) - 1)]
}
function Request-Tls($TargetHost, $Port) {
    $answer = [ordered]@{ client = $null; stream = $null; as = ''; why = '' }
    $greets = New-Object System.Net.Sockets.TcpClient
    if ($greets.ConnectAsync($TargetHost, $Port).Wait(5000)) {
        $net = $greets.GetStream()
        $net.ReadTimeout = 1000
        $head = $null
        try { $head = Read-Bytes $net 5 } catch { }
        if ($head -and $head.Count -eq 5 -and $head[4] -eq 10) {
            $answer.as = 'mysql'
            $net.ReadTimeout = 5000
            $rest = Read-Bytes $net ($head[0] + 256 * $head[1] + 65536 * $head[2] - 1)
            $end = [Array]::IndexOf($rest, [byte]0)
            # After the version: 4 bytes of the connection's number, 8 of salt, 1 filler, then what the server can do; 0x0800 is TLS.
            $can = $rest[$end + 14] + 256 * $rest[$end + 15]
            if (-not ($can -band 0x0800)) { $greets.Close(); $answer.why = 'not_a_tls_port: MySQL answers that it offers no TLS'; return $answer }
            $ask = New-Object byte[] 36
            $ask[0] = 32; $ask[3] = 1; $ask[4] = 0; $ask[5] = 0x8A; $ask[11] = 1; $ask[12] = 33
            $net.Write($ask, 0, 36)
            $answer.client = $greets; $answer.stream = $net
            return $answer
        }
        $greets.Close()
    }
    $asked = New-Object System.Net.Sockets.TcpClient
    if ($asked.ConnectAsync($TargetHost, $Port).Wait(5000)) {
        $net = $asked.GetStream()
        $net.ReadTimeout = 3000
        $net.Write([byte[]](0, 0, 0, 8, 4, 0xD2, 0x16, 0x2F), 0, 8)
        $letter = 0
        try { $letter = $net.ReadByte() } catch { }
        if ($letter -eq 83) { $answer.as = 'postgres'; $answer.client = $asked; $answer.stream = $net; return $answer }
        if ($letter -eq 78) { $answer.as = 'postgres'; $answer.why = 'not_a_tls_port: PostgreSQL answers that its TLS is off (ssl = off)' }
        $asked.Close()
    }
    return $answer
}
function Test-PortHealth($TargetHost, $Port, $Scheme) {
    $result = [ordered]@{ ok = $true; detail = ''; notAfter = $null }
    $client = $null
    $stream = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        if (-not $client.ConnectAsync($TargetHost, $Port).Wait(5000)) {
            $result.ok = $false; $result.detail = 'tls_connect_timeout'
            return $result
        }
        $stream = New-Object System.Net.Security.SslStream($client.GetStream(), $false, { $true })
        $asked = $null
        try { $stream.AuthenticateAsClient($TargetHost, $null, [System.Security.Authentication.SslProtocols]$tlsVersions, $false) }
        catch {
            $first = $_.Exception.Message
            $asked = Request-Tls $TargetHost $Port
            if (-not $asked.stream) {
                $result.ok = $false
                $result.detail = if ($asked.why) { $asked.why } else { "tls_failed: $first The listener answers neither TLS nor the way PostgreSQL and MySQL are asked for it. One that serves by name closes on an address: state it as name:port/tls" }
                return $result
            }
            $client.Close(); $client = $asked.client
            $stream = New-Object System.Net.Security.SslStream($asked.stream, $false, { $true })
            $stream.AuthenticateAsClient($TargetHost, $null, [System.Security.Authentication.SslProtocols]$tlsVersions, $false)
        }
        $expiry = ''
        if ($stream.RemoteCertificate) {
            $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($stream.RemoteCertificate)
            $result.notAfter = $cert.NotAfter.ToUniversalTime()
            $expiry = ', cert_expires=' + $result.notAfter.ToString('yyyy-MM-ddTHH:mm:ssZ')
        }
        $result.detail = "tls_ok" + $(if ($asked) { ", asked_as=" + $asked.as }) + $expiry
        if ($Scheme -ne 'https') { return $result }

        $stream.ReadTimeout = 10000
        $stream.WriteTimeout = 10000
        $request = "GET / HTTP/1.1`r`nHost: $TargetHost`r`nUser-Agent: dbabrain-tcp-port-check`r`nConnection: close`r`n`r`n"
        $bytes = [System.Text.Encoding]::ASCII.GetBytes($request)
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush()
        $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::ASCII)
        $statusLine = $reader.ReadLine()
        if (-not $statusLine) {
            $result.ok = $false; $result.detail += '; http_no_response'
            return $result
        }
        # Any HTTP status proves the listener is serving - a 302 to a sign-in page or a 401 is a
        # working front door. Only 5xx says it accepted the request and could not answer it.
        $code = 0
        if ($statusLine -match '^HTTP/\d\.\d\s+(\d{3})') { $code = [int]$Matches[1] }
        if (-not $code) {
            $result.ok = $false; $result.detail += '; http_unparsable_status: ' + $statusLine.Trim()
            return $result
        }
        $result.detail += ", http_status=$code"
        if ($code -ge 500) { $result.ok = $false; $result.detail += ' (server error)' }
        return $result
    }
    catch {
        $result.ok = $false
        if (-not $result.detail) { $result.detail = 'tls_failed: ' + $(if ($_.Exception.InnerException.InnerException) { $_.Exception.InnerException.InnerException.Message } else { $_.Exception.Message }) }
        else { $result.detail += '; http_failed: ' + $_.Exception.Message }
        return $result
    }
    finally {
        if ($stream) { $stream.Dispose() }
        if ($client) { $client.Dispose() }
    }
}

try {
    $ports = @($env:OS_TCP_PORTS -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if (-not $ports) {
        # No ports configured for this target => nothing to check. Report a benign OK (not
        # UNKNOWN, which now surfaces as a WARNING) so an unconfigured target stays quiet. Set
        # metrics.collector_env.OS_TCP_PORTS (e.g. "1433") on the target to enable the check.
        ConvertTo-Json -InputObject @((New-MetricRow 'tcp_port_status' 'not_configured' 'status' 'OK' 'No OS_TCP_PORTS configured; TCP port check skipped for this target.')) -Depth 4 -Compress
        exit 0
    }
    # The certificate the listener serves: expired, or expiring within OS_CERT_WARN_DAYS (30), is
    # WARNING - every TLS client of the endpoint refuses it on that day. Never CRITICAL, as every
    # other finding of the deeper probe. OS_NOW stands for the clock in the tests.
    $certWarnDays = if ($env:OS_CERT_WARN_DAYS) { [int]$env:OS_CERT_WARN_DAYS } else { 30 }
    $now = if ($env:OS_NOW) { ([DateTime]::Parse($env:OS_NOW, [Globalization.CultureInfo]::InvariantCulture)).ToUniversalTime() } else { [DateTime]::UtcNow }
    $defaultHost = if ($env:DBABRAIN_TARGET_HOST) { $env:DBABRAIN_TARGET_HOST.Trim() } else { '127.0.0.1' }
    $rows = @()
    foreach ($entry in $ports) {
        # [host:]port[/scheme] - scheme is tcp (default), tls, or https.
        $spec = $entry
        $scheme = 'tcp'
        if ($spec -match '^(.*)/(tcp|tls|https)$') {
            $spec = $Matches[1]
            $scheme = $Matches[2]
        }
        $hostName = $defaultHost
        $portText = $spec
        if ($spec -match '^(.+):(\d+)$') {
            $hostName = $Matches[1]
            $portText = $Matches[2]
        }
        $port = [int]$portText

        $onHost = Test-PortOn $hostName $port
        $onLoopback = $false
        if (-not $onHost -and $hostName -ne '127.0.0.1') { $onLoopback = Test-PortOn '127.0.0.1' $port }

        if ($onHost) { $value = 'OPEN'; $status = 'OK' }
        elseif ($onLoopback) { $value = 'LOOPBACK_ONLY'; $status = 'WARNING' }
        else { $value = 'CLOSED'; $status = 'CRITICAL' }

        $message = "TCP port $hostName`:$port is $value."
        if ($value -eq 'LOOPBACK_ONLY') {
            $message = "TCP port $port is listening on 127.0.0.1 but not on $hostName, so nothing outside this host can reach it."
        }
        if ($onHost -and $scheme -ne 'tcp') {
            $health = Test-PortHealth $hostName $port $scheme
            $message += " probe=$scheme, " + $health.detail
            if ($health.notAfter) {
                $left = [math]::Floor(($health.notAfter - $now).TotalDays)
                if ($health.notAfter -lt $now) {
                    $message += ", cert_expired $([math]::Floor(($now - $health.notAfter).TotalDays)) days ago"
                    $status = 'WARNING'
                }
                else {
                    $message += ", cert_days_left=$left"
                    if ($left -lt $certWarnDays) { $message += " (under $certWarnDays days: renew it)"; $status = 'WARNING' }
                }
            }
            if (-not $health.ok) {
                # The socket is open, so this is not CLOSED - the value stays OPEN and only the
                # status moves. A reader sees "open but not serving", which is the finding.
                $status = 'WARNING'
            }
        }
        $rows += New-MetricRow "$hostName`:$port" $value 'status' $status $message
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'tcp_port_status' 'UNKNOWN' 'status' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
