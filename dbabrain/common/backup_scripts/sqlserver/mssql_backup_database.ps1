# SQL Server backup on WINDOWS - one script covering FULL, DIFF and LOG, chosen by $BACKUP_LEVEL.
#
# The Windows half of mssql_backup_database.sh. Same levels, same directory layout, same file
# names, same encryption material, same retention rule, same JSON receipt - because the
# restore side reads a set without being told which script wrote it, and two layouts would mean
# two restore paths, of which one would eventually be the untested one.
#
# Runs ON the Windows host, reached over WinRM (dbabrain.common.hostcmd with access=winrm). There is
# no container here: the instance is local to the machine the script runs on.
#
# The oldest PowerShell it is written for (a Windows Server 2012 host runs 3.0). dbabrain reads this
# same line against the host's cmd_access.shell_version and refuses below it before shipping; the host's
# PowerShell refuses it too. Raise it only with every host that runs this script.
#Requires -Version 3.0
#
# THIS SCRIPT OWNS THE BACKUP CHAIN. It writes ordinary FULL/DIFF/LOG backups, not COPY_ONLY, so a
# FULL taken here resets the differential base for the whole instance. On an instance that still
# has its own Agent backup jobs that splits the chain across two locations, and a restore then
# needs both. Disable the native jobs before enabling this against an instance - that is an
# operational decision, not a config toggle.
#
# Layout, one file per backup (identical to the Linux script):
#   $BACKUP_DIR\<DB>\FULL\<DB>_FULL_<YYYYMMDD_HHMMSS>Z.bak   the stamp is UTC, and the Z says so
#   $BACKUP_DIR\<DB>\DIFF\<DB>_DIFF_<YYYYMMDD_HHMMSS>Z.bak
#   $BACKUP_DIR\<DB>\LOG\<DB>_LOG_<YYYYMMDD_HHMMSS>Z.trn
#   $BACKUP_DIR\_cert\<CERT_NAME>.cer + .pvk        the encryption certificate, exported once
#
# ENCRYPTION. With $BACKUP_ENCRYPTION_PASSWORD set, every backup is written
# `WITH ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = ...)`. SQL Server needs a certificate
# for that, so the script creates one (and the master key it hangs off) on first run and exports it
# next to the backups - a backup encrypted with a certificate that exists only inside the source
# instance cannot be restored anywhere else.
#
# THE PATHS ARE THE SQL SERVER SERVICE ACCOUNT'S, NOT THIS SCRIPT'S. BACKUP TO DISK is executed by
# the engine, so $BACKUP_DIR must be writable by the service account - a path this script can see
# and the service cannot fails with "Operating system error 5(Access is denied)" naming a
# directory that plainly exists. That is why the directories are created through the engine's own
# xp_create_subdir rather than with New-Item.
#
# Env: BACKUP_DIR (required), BACKUP_LEVEL (required: full|diff|log),
#      MSSQL_SERVER (default '.'; a named instance or FCI network name goes here),
#      MSSQL_USER + MSSQL_PASSWORD (optional; omitted = Windows auth as the WinRM account),
#      MSSQL_DATABASES (optional comma list; default = every online user database),
#      MSSQL_TAKEN_ALREADY (optional, one name a line: databases a retry leaves out),
#      BACKUP_ENCRYPTION_PASSWORD (optional, from env_secrets; absent = unencrypted),
#      BACKUP_CERT_NAME (default dbabrain_backup_cert), RETENTION_DAYS (default 14),
#      RETENTION_SECONDS (optional; a window under a day, which wins over RETENTION_DAYS).
#      RETENTION_FULL_SECONDS, RETENTION_DIFF_SECONDS, RETENTION_LOG_SECONDS (optional, all three or
#      none; seconds or keep): each folder by its own window, instead of the one above (0.35.0).
# Exit: 0 on success, non-zero on failure. Prints {"result":{"status":"ok",...}} only on a completed run.
# Receipt (0.34.0; JSON lines since 2.2 - output_script_line), as the Linux script prints it: one
# {"backup_file": ...} line per backup file written, then {"result": ...} as the last line. Its start (0.35.0)
# is when the BACKUP statement for that file began, UTC 'yyyy-MM-ddTHH:mm:ssZ'.

$ErrorActionPreference = 'Stop'

# Written straight to the error stream, never through Write-Error. With
# $ErrorActionPreference = 'Stop' — which everything else here relies on — Write-Error raises a
# terminating error, so `Write-Error ...; $failed = 1; continue` would abandon the loop instead of
# recording one failed database and going on to the next. That is the difference between "one
# database could not be backed up" and "the other eleven were never attempted".
#
# Over WinRM there is no console: the run is a remoting pipeline (pypsrp, no client host), where
# $Host.UI.WriteErrorLine goes nowhere and `exit 1` reaches the caller as 0. A failed database
# vanished there - a production server's DIFF of one database, retried every 30 minutes as "exited 0
# without printing its receipt" with nothing said. So off the console the line is a NON-terminating
# error record (-ErrorAction Continue overrides the Stop above for this one call): the pipeline's
# error stream carries it to the caller as stderr, marks the run as failed, and the loop still goes on
# to the next database. Never written to stdout: Die may be reached inside a function whose output is
# captured into a variable, and the line would be lost with it.
function Write-Stderr($text) {
    if ($Host.Name -eq 'ConsoleHost') { $Host.UI.WriteErrorLine($text) }
    else { Write-Error -Message $text -ErrorAction Continue }
}

# The receipt is JSON, one compact object per line (2.2; dbabrain.lib.script_receipt). ConvertTo-Json
# arrived in PowerShell 3.0 and 2008 R2 hosts ship 2.0, so these print its pieces: a text quoted and escaped
# (a quote, a backslash, every control character), a whole number or null.
function Get-JsonText([string]$text) {
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    foreach ($c in $text.ToCharArray()) {
        $code = [int]$c
        if ($c -eq [char]34) { [void]$sb.Append('\"') }
        elseif ($c -eq [char]92) { [void]$sb.Append('\\') }
        elseif ($code -lt 32) { [void]$sb.Append(('\u{0:x4}' -f $code)) }
        else { [void]$sb.Append($c) }
    }
    [void]$sb.Append('"')
    $sb.ToString()
}
function Get-JsonInt([string]$text) { if ($text -match '^\d+$') { [string][long]$text } else { 'null' } }

function Die($reason) {
    Write-Stderr ('{"result":{"status":"error","reason":' + (Get-JsonText $reason) + '}}')
    Remove-RunFile
    exit 1
}

# Where a stop finds this run (0.34.0): this process's id, under the run's tag - the WinRM host of the
# run (wsmprovhost) or powershell over SSH. backup-stop ends its tree, sqlcmd included: killing the
# engine session alone left this script to start the next database a second later. Removed on every
# exit below; a file left behind is harmless, since the stop only ends a process that started before
# the file was written.
$runFile = $null
if ($env:DBABRAIN_RUN_TAG) {
    $runDir = Join-Path ([IO.Path]::GetTempPath()) 'dbabrain_runs'
    New-Item -ItemType Directory -Force -Path $runDir -ErrorAction SilentlyContinue > $null
    $runFile = Join-Path $runDir "$($env:DBABRAIN_RUN_TAG).pid"
    Set-Content -LiteralPath $runFile -Value $PID -Encoding ASCII -ErrorAction SilentlyContinue
}
function Remove-RunFile { if ($runFile) { Remove-Item -LiteralPath $runFile -Force -ErrorAction SilentlyContinue } }
# Every sqlcmd of this run names it as its session's host_name, so a stop ends this run's sessions
# and never a native job's backup on the same instance.
$runHost = if ($env:DBABRAIN_RUN_TAG) { @('-H', "dbabrain:$($env:DBABRAIN_RUN_TAG)") } else { @() }

$backupDir  = $env:BACKUP_DIR
$level      = "$($env:BACKUP_LEVEL)".ToLower()
$server     = if ($env:MSSQL_SERVER) { $env:MSSQL_SERVER } else { '.' }
$mssqlUser  = $env:MSSQL_USER
$mssqlPass  = $env:MSSQL_PASSWORD
$databasesCsv = $env:MSSQL_DATABASES
$encPassword  = $env:BACKUP_ENCRYPTION_PASSWORD
$certName   = if ($env:BACKUP_CERT_NAME) { $env:BACKUP_CERT_NAME } else { 'dbabrain_backup_cert' }
$retentionDays = if ($env:RETENTION_DAYS) { $env:RETENTION_DAYS } else { '14' }

if (-not $backupDir) { Die 'BACKUP_DIR is not set.' }
if ($level -notin @('full', 'diff', 'log')) { Die "BACKUP_LEVEL must be full, diff or log: '$($env:BACKUP_LEVEL)'." }
if ($retentionDays -notmatch '^\d+$') { Die "RETENTION_DAYS must be a whole number of days: '$retentionDays'." }
$retentionDays = [int]$retentionDays
# A window under a day arrives in seconds, because days cannot say it - the Linux script's rule.
$retentionSeconds = $env:RETENTION_SECONDS
if ($retentionSeconds -and $retentionSeconds -notmatch '^\d+$') { Die "RETENTION_SECONDS must be a whole number of seconds: '$retentionSeconds'." }
# Per file type (0.35.0) - the Linux script's rule: FULL, DIFF and LOG each by its own window, all
# three or none, seconds (at least 60) or keep.
$perType = @{}
foreach ($kind in @('FULL', 'DIFF', 'LOG')) {
    $value = [Environment]::GetEnvironmentVariable("RETENTION_${kind}_SECONDS")
    if ($value) { $perType[$kind] = $value }
}
if ($perType.Count -gt 0) {
    foreach ($kind in @('FULL', 'DIFF', 'LOG')) {
        $value = $perType[$kind]
        if ($value -eq 'keep') { continue }
        if (-not $value -or $value -notmatch '^\d+$' -or [int]$value -lt 60) {
            Die "RETENTION_${kind}_SECONDS must be seconds (at least 60) or keep: '$value'."
        }
    }
}
# Only the files written before a moment are the age window's (0.39.0) - the Linux script's rule:
# an entry whose files are released by the repository copy hands RETENTION_ONLY_BEFORE (epoch
# seconds, UTC), the moment from which its files go there; a file written since is deleted only
# after its copy is proven, never here.
$onlyBefore = $null
$onlyBeforeSaid = ''
if ($env:RETENTION_ONLY_BEFORE) {
    if ($env:RETENTION_ONLY_BEFORE -notmatch '^\d+$') { Die "RETENTION_ONLY_BEFORE must be epoch seconds: '$($env:RETENTION_ONLY_BEFORE)'." }
    $onlyBefore = [DateTimeOffset]::FromUnixTimeSeconds([long]$env:RETENTION_ONLY_BEFORE).UtcDateTime
    $onlyBeforeSaid = " (only files written before $($onlyBefore.ToString('yyyy-MM-ddTHH:mm:ssZ')): the newer are the repository copy's to release)"
}
# A SQL login needs both halves. One without the other silently falls back to Windows auth and
# backs up as whoever WinRM connected as - which may have rights the operator did not intend.
if ($mssqlUser -and -not $mssqlPass) { Die 'MSSQL_USER is set without MSSQL_PASSWORD.' }
if ($mssqlPass -and -not $mssqlUser) { Die 'MSSQL_PASSWORD is set without MSSQL_USER.' }
# sqlcmd reads the login's password from SQLCMDPASSWORD when no -P is given: never on its command line.
if ($mssqlPass) { $env:SQLCMDPASSWORD = $mssqlPass }

$backupDir = $backupDir.TrimEnd('\', '/')

# --------------------------------------------------------------------------- #
# Talking to the instance.
# --------------------------------------------------------------------------- #
# sqlcmd.exe rather than Invoke-Sqlcmd: the cmdlet lives in the SqlServer/SQLPS module, which is
# not installed on every SQL Server host, and discovering that on a backup night is not the moment.
# sqlcmd ships with the engine.
# The first one on PATH, as a single object: a host can hold several (ODBC 130 x64, ODBC 130 x86 and SQL
# 2008's 100), and Get-Command then answers an array whose path is no command.
$sqlcmd = @(Get-Command sqlcmd.exe -CommandType Application -ErrorAction SilentlyContinue)[0]
if (-not $sqlcmd) {
    foreach ($candidate in @(
        "$env:ProgramFiles\Microsoft SQL Server\Client SDK\ODBC\170\Tools\Binn\sqlcmd.exe",
        "$env:ProgramFiles\Microsoft SQL Server\Client SDK\ODBC\130\Tools\Binn\sqlcmd.exe",
        "${env:ProgramFiles(x86)}\Microsoft SQL Server\Client SDK\ODBC\170\Tools\Binn\sqlcmd.exe")) {
        if (Test-Path -LiteralPath $candidate) { $sqlcmd = Get-Item -LiteralPath $candidate; break }
    }
}
if (-not $sqlcmd) { Die 'sqlcmd.exe not found on this host.' }
# Not `??`: null-coalescing is PowerShell 7+, a parser error that kills the whole script before a single
# line of it runs. And not `.Source` alone: the hosts run Windows PowerShell 3.0 to 5.1, and on 3.0 an
# ApplicationInfo has `.Path` but neither `.Source` nor `.FullName` (a Windows Server 2012 host: "The
# expression after '&' ... produced a object that was not valid"). A file found by Test-Path is a
# FileInfo, which has `.FullName`.
$sqlcmdPath = $null
foreach ($name in @('Path', 'Source', 'FullName')) {
    $property = $sqlcmd.PSObject.Properties[$name]
    if ($property -and $property.Value) { $sqlcmdPath = [string]$property.Value; break }
}
if (-not $sqlcmdPath) { Die 'sqlcmd.exe was found but its path could not be read.' }

# `-C` (trust the server certificate) exists in sqlcmd 18+ and is REQUIRED there, because 18
# defaults to Encrypt=yes and a local instance usually has a self-signed certificate. Older
# sqlcmd rejects the flag outright. Probed once rather than assumed: guessing wrong fails every
# statement with a message about encryption that reads like a server problem.
$script:trustFlag = $null
function Get-TrustFlag {
    # sqlcmd's errors are read from its exit code. A line of it on stderr, merged as below, is a terminating error
    # under the Stop above: it ended the whole run at the first database whose backup wrote one. In each function
    # that starts sqlcmd, for that function alone.
    $ErrorActionPreference = 'Continue'
    if ($null -ne $script:trustFlag) { return $script:trustFlag }
    foreach ($attempt in @(@('-C'), @())) {
        $sqlArgs = @('-S', $server, '-b', '-h', '-1', '-W', '-Q', 'SET NOCOUNT ON; SELECT 1') + $attempt
        if ($mssqlUser) { $sqlArgs += @('-U', $mssqlUser) } else { $sqlArgs += '-E' }
        & $sqlcmdPath @sqlArgs > $null 2>&1
        if ($LASTEXITCODE -eq 0) { $script:trustFlag = $attempt; return $script:trustFlag }
    }
    Die "cannot log in to '$server' (tried with and without -C)."
}

# -x: sqlcmd takes the text as it is. Without it a `$(NAME)` in a database's name is a variable of
# sqlcmd's own, put in from the environment - where the login's password is.
function Invoke-Sql($query) {
    $ErrorActionPreference = 'Continue'
    $sqlArgs = @('-S', $server, '-b', '-x', '-Q', $query) + (Get-TrustFlag) + $runHost
    if ($mssqlUser) { $sqlArgs += @('-U', $mssqlUser) } else { $sqlArgs += '-E' }
    $output = & $sqlcmdPath @sqlArgs 2>&1
    return @{ ok = ($LASTEXITCODE -eq 0); output = ($output -join "`n") }
}

# A batch that carries a secret (the encryption password) is read from a file only this account can
# read, deleted at once - never `-Q`, which is sqlcmd's command line.
function Invoke-SqlSecret($query) {
    $ErrorActionPreference = 'Continue'
    # Not New-TemporaryFile: that cmdlet is PowerShell 5.0 and up (a 3.0 host).
    $file = Get-Item -LiteralPath ([System.IO.Path]::GetTempFileName())
    try {
        Set-Content -LiteralPath $file.FullName -Value $query -Encoding UTF8
        $sqlArgs = @('-S', $server, '-b', '-x', '-i', $file.FullName) + (Get-TrustFlag) + $runHost
        if ($mssqlUser) { $sqlArgs += @('-U', $mssqlUser) } else { $sqlArgs += '-E' }
        $output = & $sqlcmdPath @sqlArgs 2>&1
        return @{ ok = ($LASTEXITCODE -eq 0); output = ($output -join "`n") }
    } finally {
        Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue
    }
}

function Get-SqlRows($query) {
    $ErrorActionPreference = 'Continue'
    $sqlArgs = @('-S', $server, '-b', '-x', '-h', '-1', '-W', '-Q', "SET NOCOUNT ON; $query") + (Get-TrustFlag) + $runHost
    if ($mssqlUser) { $sqlArgs += @('-U', $mssqlUser) } else { $sqlArgs += '-E' }
    $output = & $sqlcmdPath @sqlArgs 2>&1
    if ($LASTEXITCODE -ne 0) { Die "query failed: $($output -join ' ')" }
    # Rows are what sqlcmd wrote to stdout (2.2). Under 2>&1 a line on stderr is an ErrorRecord, and it was
    # read as a row: a warning printed first became the edition, or the count of FULL backups that decides the
    # weekly full.
    return @($output | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] } |
             ForEach-Object { "$_".Trim() } |
             Where-Object { $_ -and $_ -notmatch '^\(\d+ rows affected\)$' })
}

function Get-SqlEscaped($value) { return "$value".Replace("'", "''") }
# A name inside [brackets]: `]` is what ends it there, so `]` is what is doubled.
function Get-SqlName($value) { return "$value".Replace(']', ']]') }

# --------------------------------------------------------------------------- #
# Encryption material: a master key + certificate, created once and exported so the
# backups can be restored on another instance.
# --------------------------------------------------------------------------- #
$encryptClause = ''
if ($encPassword) {
    $escPw   = Get-SqlEscaped $encPassword
    $escCert = Get-SqlEscaped $certName
    $certDir = "$backupDir\_cert"
    $result = Invoke-Sql "EXEC master.dbo.xp_create_subdir '$(Get-SqlEscaped $certDir)';"
    if (-not $result.ok) { Die "cannot create $certDir (the SQL Server service account must be able to write there): $($result.output)" }

    $result = Invoke-SqlSecret @"
IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = '##MS_DatabaseMasterKey##')
    CREATE MASTER KEY ENCRYPTION BY PASSWORD = '$escPw';
IF NOT EXISTS (SELECT 1 FROM sys.certificates WHERE name = '$escCert')
    CREATE CERTIFICATE [$certName] WITH SUBJECT = 'dbabrain backup encryption';
"@
    if (-not $result.ok) { Die "could not create the backup master key/certificate: $($result.output)" }

    # Export once. Without the .cer/.pvk pair beside the backups, an encrypted backup is
    # restorable only on the instance that wrote it - which defeats the point of taking it.
    # Asked of the engine, not of this script: the file is written by the service account and may
    # sit on a share this session cannot read.
    # Asked through xp_fileexist rather than Test-Path: the file was written by the SQL Server
    # service account and may sit on a share this WinRM session cannot read, in which case
    # Test-Path says "no" and the certificate is exported again over the top of itself.
    # 0.37.0: a certificate dbabrain's vault holds (BACKUP_CERT_HELD_THUMBPRINTS, by thumbprint) was
    # taken off this server on purpose - it is not exported beside the backups again. A thumbprint the
    # vault does not hold (a new certificate) is exported as before, and said, so it is taken too.
    $held = @("$env:BACKUP_CERT_HELD_THUMBPRINTS".Split(',') | ForEach-Object { $_.Trim().ToLower() } | Where-Object { $_ })
    $thumb = "$(@(Get-SqlRows "SELECT LOWER(CONVERT(varchar(40), thumbprint, 2)) FROM sys.certificates WHERE name = N'$escCert';")[0])".Trim().ToLower()
    $heldByVault = $thumb -and ($held -contains $thumb)
    if ($heldByVault) {
        "backup certificate $certName (thumbprint $thumb) is kept by dbabrain - not exported"
    } elseif ($held.Count -gt 0) {
        "warning: backup certificate $certName has thumbprint $thumb, which dbabrain's vault does not hold - exported; take it with take-certificate"
    }
    $certExists = @('1')
    if (-not $heldByVault) {
        $certExists = (Get-SqlRows "DECLARE @e int; EXEC master.dbo.xp_fileexist '$(Get-SqlEscaped "$certDir\$certName.cer")', @e OUTPUT; SELECT @e;")
    }
    if (@($certExists)[0] -ne '1') {
        $result = Invoke-SqlSecret @"
BACKUP CERTIFICATE [$certName]
    TO FILE = '$(Get-SqlEscaped "$certDir\$certName.cer")'
    WITH PRIVATE KEY (
        FILE = '$(Get-SqlEscaped "$certDir\$certName.pvk")',
        ENCRYPTION BY PASSWORD = '$escPw'
    );
"@
        if (-not $result.ok) { Die "could not export the backup certificate to ${certDir}: $($result.output)" }
        "exported backup certificate: $certDir\$certName.cer"
    }
    # The engine writes the pair readable by its own service account only, so a restore that reads
    # the backups through the share was refused the certificate sitting beside them (the source's
    # share login read every .bak and .trn and got "access denied" on _cert). Given the folder's own
    # permissions - the backups' - on every run, so a pair exported by an older version is opened
    # too. The .pvk stays encrypted by the backup passphrase either way.
    $certParts = @()
    if (-not $heldByVault) { $certParts = @("$certDir\$certName.cer", "$certDir\$certName.pvk") }
    foreach ($part in $certParts) {
        $out = & icacls $part /reset /Q 2>&1
        if ($LASTEXITCODE -ne 0) {
            "warning: could not give $part the backups' own permissions ($(@($out) -join ' ')); a restore " +
            "reading it through the share will be refused - its entry can name backup_certificate.source_dir"
        }
    }
    $encryptClause = ", ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = [$certName])"
}

# --------------------------------------------------------------------------- #
# Which databases.
# --------------------------------------------------------------------------- #
if ($databasesCsv) {
    $names = @($databasesCsv -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
} else {
    # Online user databases only. tempdb is never backed up; model/msdb/master are excluded
    # because restoring them onto a different instance is a different operation entirely.
    # A LOG backup additionally needs FULL recovery - a SIMPLE database has no log chain and
    # BACKUP LOG on it fails, so it is filtered out rather than allowed to fail the job.
    $recoveryFilter = if ($level -eq 'log') { "AND recovery_model_desc <> 'SIMPLE'" } else { '' }
    # In brackets, so nothing that trims or filters a line takes a part of a name or a whole one. A line
    # break inside a name becomes a control character: one name, refused, and not two others.
    $listed = Get-SqlRows @"
SELECT N'[' + RTRIM(REPLACE(REPLACE(name, NCHAR(13), NCHAR(1)), NCHAR(10), NCHAR(1))) + N']' FROM sys.databases
 WHERE database_id > 4 AND state_desc = 'ONLINE' AND is_read_only = 0
   $recoveryFilter
 ORDER BY name;
"@
    $names = @(foreach ($line in @($listed)) {
        if ($line -notmatch '^\[.*\]$') { Die "cannot read which databases this instance has: $line" }
        $line.Substring(1, $line.Length - 2)
    })
}
# A name is whatever a login that may create a database typed. Its files lie in a folder of that name, so
# one that is no folder of its own is refused by name; the run goes on to the next database and ends
# failed. On Windows that is also a character no folder takes - a double quote among them, which would end
# the argument it stands in on sqlcmd's command line - and a dot at the end, which Windows drops: `HR.`
# would write into the folder of `HR`. A space in front the engine drops from the file it writes, so the
# backup is not where its name says.
$databases = @()
$refused = @()
# What the job backed up already before it failed, one name a line: its retry leaves those out, the listed
# and the found alike, and takes the rest.
$takenAlready = @("$env:MSSQL_TAKEN_ALREADY" -split "\r?\n" | Where-Object { $_ })
foreach ($name in $names) {
    if ($takenAlready -ccontains $name) { "-- left out, backed up already before this retry: $name"; continue }
    if ($name -and $name -notmatch '[\x00-\x1f\x7f"*/:<>?\\|]' -and $name -notmatch '^ |[. ]$') { $databases += $name; continue }
    $refused += "'" + ($name -replace '[\x00-\x1f\x7f]', '?') + "'"
    Write-Stderr "ERROR not backed up, its name cannot be a folder: $($refused[-1])"
}
# Nothing to back up is no success by itself (2.10.0): an instance whose databases are all SUSPECT or
# RECOVERY_PENDING ended `ok` every night. The run fails and names each database it passed over, and why. Two
# cases end ok as they did: a retry whose databases were all taken before it, and a LOG job of an instance whose
# online databases keep no log chain (SIMPLE, read-only).
if ($databases.Count -eq 0 -and $refused.Count -eq 0 -and -not $databasesCsv -and $names.Count -eq 0) {
    $passedOver = @(@(Get-SqlRows @"
SELECT N'[' + REPLACE(REPLACE(name, NCHAR(13), NCHAR(1)), NCHAR(10), NCHAR(1)) + N'] ' + state_desc
     + CASE WHEN is_read_only = 1 THEN N', read-only' ELSE N'' END + N', ' + recovery_model_desc
  FROM sys.databases WHERE database_id > 4 ORDER BY CASE WHEN state_desc = 'ONLINE' THEN 1 ELSE 0 END, name;
"@) | Where-Object { $_ })
    if ($level -ne 'log' -or @($passedOver | Where-Object { $_ -notmatch '\] ONLINE' }).Count -gt 0) {
        $why = 'the instance has no user database, or this login sees none'
        if ($passedOver.Count -gt 0) { $why = "passed over $($passedOver -join '; ')" }
        Die "no database to back up at level ${level}: $why."
    }
}
if ($databases.Count -eq 0 -and $refused.Count -eq 0) {
    '{"result":{"status":"ok","level":' + (Get-JsonText $level) + ',"databases":[],"note":' + `
        (Get-JsonText "no database to back up at level $level") + '}}'
    Remove-RunFile
    exit 0
}

# A DIFF with no FULL behind it cannot be restored; SQL Server would silently promote it to a full
# ("base backup not found" only appears at restore time on some paths). Refuse instead - that database
# alone: one created since the last full stopped the DIFF of every other. The run ends failed.
$baseless = @()
if ($level -eq 'diff') {
    $withFull = @()
    foreach ($db in $databases) {
        $count = @(Get-SqlRows "SELECT COUNT(*) FROM msdb.dbo.backupset WHERE database_name = '$(Get-SqlEscaped $db)' AND type = 'D';")[0]
        if ("$count" -match '^\d+$' -and [int]$count -gt 0) { $withFull += $db; continue }
        $baseless += "'$db'"
        if ("$count" -match '^\d+$') {
            Write-Stderr "ERROR not backed up, no FULL backup exists for $db; a DIFF would have nothing to restore onto"
        } else { Write-Stderr "ERROR not backed up, cannot read the backup history of $db" }
    }
    $databases = $withFull
}

# One receipt line per file written (0.34.0), the Linux script's line: the sha256 taken here, where
# the file lies, through .NET - Get-FileHash arrived in PowerShell 4.0 and 2008 R2 hosts ship 2.0.
# A file this account cannot read is still listed, with an empty sha256: recorded as unverified.
function Write-FileReceipt([string]$db, [string]$type, [string]$path, [string]$verify, [string]$started) {
    $size = ''
    $sha = ''
    try {
        $item = Get-Item -LiteralPath $path
        $size = [string]$item.Length
        $hasher = [System.Security.Cryptography.SHA256]::Create()
        $stream = [System.IO.File]::OpenRead($item.FullName)
        try { $sha = [BitConverter]::ToString($hasher.ComputeHash($stream)).Replace('-', '').ToLower() }
        finally { $stream.Close() }
    } catch {
        Write-Stderr "warning: could not hash $path - $($_.Exception.Message)"
    }
    # Whether the file is encrypted is what this script wrote it with: WITH ENCRYPTION exactly when
    # a passphrase was given (a statement that cannot encrypt fails rather than writing it plain).
    $fileEncrypted = if ($encPassword) { 'true' } else { 'false' }
    # No container on Windows: the path the engine wrote is the server's own.
    '{"backup_file":{"db":' + (Get-JsonText $db) + ',"type":' + (Get-JsonText $type) + ',"size":' + (Get-JsonInt $size) + `
        ',"sha256":' + (Get-JsonText $sha) + ',"verify":' + (Get-JsonText $verify) + ',"encrypted":' + $fileEncrypted + `
        ',"start":' + (Get-JsonText $started) + ',"host_path":' + (Get-JsonText $path) + ',"container":"","path":' + `
        (Get-JsonText $path) + '}}'
}

# --------------------------------------------------------------------------- #
# Back up.
# --------------------------------------------------------------------------- #
# Express has no backup compression (0.38.0): `WITH COMPRESSION` is refused there (error 1844), so the
# first Express instance given to this script would have failed every backup of every level. Asked of
# the instance itself - EngineEdition 4 is Express, whatever its year - never assumed from the
# instance's name: an instance named SQLEXPRESS can be a Developer edition.
$engineEdition = "$(@(Get-SqlRows "SELECT CAST(SERVERPROPERTY('EngineEdition') AS int);")[0])".Trim()
$compressClause = if ($engineEdition -eq '4') { '' } else { ', COMPRESSION' }
if (-not $compressClause) { "-- Express edition: backups are written without compression" }

# UTC, and marked: without the Z the name read as local time on a node that runs on +07.
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd_HHmmss') + 'Z'
$failed = if ($refused.Count -gt 0 -or $baseless.Count -gt 0) { 1 } else { 0 }
foreach ($db in $databases) {
    switch ($level) {
        'full' { $sub = 'FULL'; $ext = 'bak'; $clause = '' }
        'diff' { $sub = 'DIFF'; $ext = 'bak'; $clause = ', DIFFERENTIAL' }
        'log'  { $sub = 'LOG';  $ext = 'trn'; $clause = '' }
    }
    $targetDir  = "$backupDir\$db\$sub"
    $targetFile = "$targetDir\${db}_${sub}_$stamp.$ext"

    $result = Invoke-Sql "EXEC master.dbo.xp_create_subdir '$(Get-SqlEscaped $targetDir)';"
    if (-not $result.ok) {
        Write-Stderr "ERROR mkdir failed: $targetDir - $($result.output)"
        $failed = 1
        continue
    }

    $escFile = Get-SqlEscaped $targetFile
    $escName = Get-SqlName $db
    if ($level -eq 'log') {
        $statement = "BACKUP LOG [$escName] TO DISK = '$escFile' WITH INIT, CHECKSUM$compressClause$encryptClause;"
    } else {
        $statement = "BACKUP DATABASE [$escName] TO DISK = '$escFile' WITH INIT, CHECKSUM$compressClause$clause$encryptClause;"
    }

    "-- $db $level -> $targetFile"
    # When this file's backup began: the run's start is the first database's, not this one's.
    $started = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    $result = Invoke-Sql $statement
    if ($result.ok) {
        # CHECKSUM on the way in is only half of it: VERIFYONLY re-reads what landed on disk,
        # which is the difference between "the command returned" and "the file is restorable".
        # WITH CHECKSUM (0.34.0): every page checksum the backup carries is checked as it is read.
        $verify = Invoke-Sql "RESTORE VERIFYONLY FROM DISK = '$escFile' WITH CHECKSUM;"
        $verdict = 'passed'
        if (-not $verify.ok) {
            Write-Stderr "ERROR verify failed: $targetFile - $($verify.output)"
            $failed = 1
            $verdict = 'failed'
        }
        Write-FileReceipt $db $sub $targetFile $verdict $started
    } else {
        Write-Stderr "ERROR backup failed: $db ($level) - $($result.output)"
        $failed = 1
    }
}

# --------------------------------------------------------------------------- #
# Retention: age-based, but never past the newest FULL.
# --------------------------------------------------------------------------- #
# Deleting by age alone can remove the FULL that every retained DIFF/LOG restores onto, leaving a
# backup set that looks present and cannot be used. The rule is the Linux script's: keep everything
# at or newer than the newest FULL, whatever its age, and apply the age cut only below that.
$cutoff = if ($retentionSeconds) { (Get-Date).AddSeconds(-1 * [int]$retentionSeconds) } else { (Get-Date).AddDays(-1 * $retentionDays) }
$retentionWindow = if ($retentionSeconds) { "${retentionSeconds}s" } else { "${retentionDays}d" }
#
# Only this script's own files (2.10): <DB>_<FULL|DIFF|LOG>_<YYYYMMDD_HHMMSS>Z. Until then every .bak and .trn there went by its age,
# and a copy somebody had taken by hand before a change, or another tool's, went with them; the newest .bak of anybody was taken for the
# newest full, below which the age cuts.
foreach ($db in $databases) {
    $dbDir = "$backupDir\$db"
    if (-not (Test-Path -LiteralPath $dbDir)) { continue }
    $ownName = @{}
    foreach ($kind in @('FULL', 'DIFF', 'LOG')) {
        $ownName[$kind] = '^' + [regex]::Escape($db) + "_${kind}_[0-9]{8}_[0-9]{6}Z\." + $(if ($kind -eq 'LOG') { 'trn' } else { 'bak' }) + '$'
    }
    $newestFull = Get-ChildItem -LiteralPath "$dbDir\FULL" -File -ErrorAction SilentlyContinue |
                  Where-Object { $_.Name -match $ownName['FULL'] } |
                  Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $newestFull) { continue }   # nothing to anchor retention to; keep everything
    # >>> retention per type
    if ($perType.Count -gt 0) {
        foreach ($kind in @('FULL', 'DIFF', 'LOG')) {
            if ($perType[$kind] -eq 'keep') {
                "retention: $db $kind kept (keep), below its newest full $($newestFull.Name)"
                continue
            }
            $kindCutoff = (Get-Date).AddSeconds(-1 * [int]$perType[$kind])
            $aged = @(Get-ChildItem -LiteralPath "$dbDir\$kind" -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -match $ownName[$kind] -and $_.LastWriteTime -lt $kindCutoff -and $_.LastWriteTime -lt $newestFull.LastWriteTime -and
                               (-not $onlyBefore -or $_.LastWriteTimeUtc -lt $onlyBefore) })
            $removed = 0
            foreach ($file in $aged) {
                Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue
                if (-not (Test-Path -LiteralPath $file.FullName)) { $removed++ }
            }
            "retention: $db $kind removed $removed file(s) past its window ($($perType[$kind])s), below its newest full $($newestFull.Name)$onlyBeforeSaid"
        }
        continue
    }
    # <<< retention per type
    $aged = @(Get-ChildItem -LiteralPath $dbDir -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match $ownName['FULL'] -or $_.Name -match $ownName['DIFF'] -or $_.Name -match $ownName['LOG'] } |
        Where-Object { $_.LastWriteTime -lt $cutoff -and $_.LastWriteTime -lt $newestFull.LastWriteTime -and
                       (-not $onlyBefore -or $_.LastWriteTimeUtc -lt $onlyBefore) })
    # Counted as they go, so the run says what the window removed - the Linux script's line
    # (0.27.0). A file that could not be removed is not counted.
    $removed = 0
    foreach ($file in $aged) {
        Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $file.FullName)) { $removed++ }
    }
    "retention: $db removed $removed file(s) past the window ($retentionWindow), below its newest full $($newestFull.Name)$onlyBeforeSaid"
}

if ($failed -ne 0) {
    $why = "one or more $level backups failed."
    if ($baseless.Count -gt 0) {
        $why += " Not backed up, no FULL backup of it is known to the server, which a DIFF is restored onto: " +
                "$($baseless -join ', '). Run the full job first."
    }
    if ($refused.Count -gt 0) {
        $why += " Not backed up, a name that cannot be a folder (a control character, one of \ / : * ? `"" +
                " < > |, a space in front, or a dot at its end): $($refused -join ', '). Rename it."
    }
    Die $why
}
$encrypted = if ($encPassword) { 'true' } else { 'false' }
$databasesJson = @($databases | ForEach-Object { Get-JsonText ([string]$_) }) -join ','
'{"result":{"status":"ok","level":' + (Get-JsonText $level) + ',"databases":[' + $databasesJson + '],"encrypted":' + `
    $encrypted + '}}'
Remove-RunFile
