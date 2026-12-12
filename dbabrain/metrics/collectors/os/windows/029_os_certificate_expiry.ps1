$ErrorActionPreference = 'Stop'
# OS_CERTIFICATE_EXPIRY (Windows, 2.1.0; audit 20261211 Windows gap 7): the server certificates in the
# machine store, and the one SQL Server is configured to serve.
#
# OS_TCP_PORT_STATUS grades the certificate a probed port hands out; nothing read the store, where a
# certificate SQL Server is configured with can expire unseen until the service will not start with
# it, or every client that validates it fails on one day (Microsoft, "Certificate requirements for
# SQL Server").
# - One row per certificate in Cert:\LocalMachine\My with a private key and Server Authentication in
#   its enhanced key usage (or no usage list, which allows every use): value days left, expired or
#   fewer than OS_CERT_WARN_DAYS (30) WARNING - unless a newer certificate of the same subject in the
#   store is valid past it (renewed: LOGGING, named).
# - Each SQL Server instance whose network configuration names a certificate (the SuperSocketNetLib
#   key's Certificate value): sql:<instance> - expired CRITICAL, within OS_CERT_WARN_DAYS WARNING, a
#   thumbprint the store does not hold WARNING. An instance that names none serves its own generated
#   certificate: no row.
# Read only: listing the machine store and reading the registry change nothing.
# OS_CERT_FIXTURE (JSON: Thumbprint, Subject, NotAfter, HasPrivateKey, ServerAuth) and
# OS_SQL_CERT_FIXTURE (JSON: instance -> thumbprint) stand for the host in the tests; nothing sets
# them on a host.
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
function Get-Clean($Text) { return (([string]$Text) -replace ',', ';').Trim() }
try {
    $warnDays = Get-Setting 'OS_CERT_WARN_DAYS' 30
    $now = Get-Date
    $fixture = [Environment]::GetEnvironmentVariable('OS_CERT_FIXTURE')
    if ($fixture) {
        # Parenthesised: Windows PowerShell's ConvertFrom-Json hands an array on as one object.
        $certs = @((Get-Content -Raw -Path $fixture | ConvertFrom-Json) | ForEach-Object {
            New-Object PSObject -Property @{ Thumbprint = [string]$_.Thumbprint; Subject = [string]$_.Subject
                NotAfter = [datetime]$_.NotAfter; HasPrivateKey = [bool]$_.HasPrivateKey; ServerAuth = [bool]$_.ServerAuth }
        })
    }
    else {
        $certs = @(Get-ChildItem -Path 'Cert:\LocalMachine\My' | ForEach-Object {
            $usages = @($_.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.37' } |
                ForEach-Object { $_.EnhancedKeyUsages } | ForEach-Object { $_.Value })
            New-Object PSObject -Property @{ Thumbprint = [string]$_.Thumbprint; Subject = [string]$_.Subject
                NotAfter = $_.NotAfter; HasPrivateKey = [bool]$_.HasPrivateKey
                ServerAuth = ($usages.Count -eq 0 -or $usages -contains '1.3.6.1.5.5.7.3.1') }
        })
    }
    $byThumbprint = @{}
    foreach ($cert in $certs) { $byThumbprint[$cert.Thumbprint.ToUpper()] = $cert }

    $sqlFixture = [Environment]::GetEnvironmentVariable('OS_SQL_CERT_FIXTURE')
    $sqlCerts = @{}
    if ($sqlFixture) {
        $read = Get-Content -Raw -Path $sqlFixture | ConvertFrom-Json
        foreach ($property in $read.PSObject.Properties) { $sqlCerts[$property.Name] = [string]$property.Value }
    }
    else {
        $names = 'HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL'
        if (Test-Path $names) {
            $instances = Get-ItemProperty -Path $names
            foreach ($property in $instances.PSObject.Properties) {
                if ($property.Name -like 'PS*') { continue }
                $key = "HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\$($property.Value)\MSSQLServer\SuperSocketNetLib"
                try { $thumbprint = [string](Get-ItemProperty -Path $key -Name Certificate -ErrorAction Stop).Certificate } catch { $thumbprint = '' }
                if ($thumbprint.Trim()) { $sqlCerts[$property.Name] = $thumbprint.Trim() }
            }
        }
    }

    $rows = @()
    $shown = @($certs | Where-Object { $_.HasPrivateKey -and $_.ServerAuth } | Sort-Object NotAfter)
    foreach ($cert in $shown) {
        $days = [math]::Floor(($cert.NotAfter - $now).TotalDays)
        $renewal = @($certs | Where-Object { $_.Subject -eq $cert.Subject -and $_.Thumbprint -ne $cert.Thumbprint -and
            $_.NotAfter -gt $cert.NotAfter -and ($_.NotAfter - $now).TotalDays -ge $warnDays } | Select-Object -First 1)
        $users = @($sqlCerts.Keys | Where-Object { $sqlCerts[$_].ToUpper() -eq $cert.Thumbprint.ToUpper() })
        if ($days -ge $warnDays) { $status = 'OK'; $why = 'valid' }
        elseif ($renewal.Count -gt 0 -and $users.Count -eq 0) {
            $status = 'LOGGING'; $why = "renewed by $($renewal[0].Thumbprint) (valid to $($renewal[0].NotAfter.ToString('yyyy-MM-dd')))"
        }
        elseif ($days -lt 0) { $status = 'WARNING'; $why = "expired $(-$days) day(s) ago" }
        else { $status = 'WARNING'; $why = "expires in $days day(s)" }
        $usedBy = if ($users.Count -gt 0) { ", sql_server=$($users -join ';')" } else { '' }
        $rows += New-MetricRow "cert:$($cert.Thumbprint)" $days 'days' $status (
            "subject=$(Get-Clean $cert.Subject), not_after=$($cert.NotAfter.ToString('yyyy-MM-dd HH:mm')), days_left=$days, " +
            "warn_days=$warnDays$usedBy - $why")
    }
    foreach ($instance in ($sqlCerts.Keys | Sort-Object)) {
        $thumbprint = $sqlCerts[$instance].ToUpper()
        $cert = $byThumbprint[$thumbprint]
        if (-not $cert) {
            $rows += New-MetricRow "sql:$instance" 'not_in_store' 'days' 'WARNING' (
                "SQL Server instance $instance is configured with certificate $thumbprint and Cert:\LocalMachine\My does not hold it - " +
                "with Force Encryption the instance will not start on it")
            continue
        }
        $days = [math]::Floor(($cert.NotAfter - $now).TotalDays)
        if ($days -lt 0) { $status = 'CRITICAL'; $why = "expired $(-$days) day(s) ago - clients that validate it fail and the service may not start with it" }
        elseif ($days -lt $warnDays) { $status = 'WARNING'; $why = "expires in $days day(s) - put the renewed one in the instance's network configuration" }
        else { $status = 'OK'; $why = 'valid' }
        $rows += New-MetricRow "sql:$instance" $days 'days' $status (
            "instance=$instance, thumbprint=$thumbprint, subject=$(Get-Clean $cert.Subject), not_after=$($cert.NotAfter.ToString('yyyy-MM-dd HH:mm')), " +
            "days_left=$days, warn_days=$warnDays - $why")
    }
    if (-not $rows) {
        $rows = @(New-MetricRow 'certificates' 0 'certificates' 'OK' 'No server certificate with a private key in Cert:\LocalMachine\My, and no SQL Server instance names one.')
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'certificates' 'UNKNOWN' 'days' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
