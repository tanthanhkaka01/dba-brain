# Stop one running backup on this Windows host (0.34.0, 1.238) - common.cli backup-stop runs it.
#
# Order matters. On a production SQL Server (2026-10-29) the engine session doing the backup was killed first;
# the script driving it reconnected a second later and backed up the next database, 548 GB, for
# another hour. It was stopped by ending the run's WinRM host (wsmprovhost) and its sqlcmd. So:
#   1. the run's own process tree - under the pid the backup script wrote to
#      %TEMP%\dbabrain_runs\<tag>.pid - so nothing is left to start the next database;
#   2. then, for SQL Server, every session the run opened: its sqlcmd named each one
#      host_name = dbabrain:<tag>, so a native job's backup on the same instance is never touched;
#   3. then what is left, said.
#
# A pid is ended only when that process started before the pid file was written: a file left behind
# by a run that died must not end whatever process has that number now. PowerShell 2.0 (Server 2008
# R2) has no Get-CimInstance; Win32_Process through Get-WmiObject works on every version here.
#
# Env: DBABRAIN_RUN_TAG (required), DB_TYPE, and for sqlserver MSSQL_SERVER, MSSQL_USER,
# MSSQL_PASSWORD (Windows authentication when MSSQL_USER is empty) - the run's own login.
# Prints one {"stop_step": ...} JSON line per step (output_receipt_stop_step), then {"result": {"status": "ok"}}
# - STOP<TAB>key=value lines and RESULT=ok until 2.2 (1.624). A refusal is a JSON error result on stderr.

# Compact JSON, one object per line (2.2, 1.624; dbabrain.lib.script_receipt): PowerShell 2.0 has no
# ConvertTo-Json, so a text is quoted and escaped here, a whole number or null.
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
    # Off the console (WinRM) WriteErrorLine goes nowhere and `exit 2` arrives as 0: the refusal is
    # an error record there, which the caller reads as stderr (see mssql_backup_database.ps1).
    $line = '{"result":{"status":"error","reason":' + (Get-JsonText $reason) + '}}'
    if ($Host.Name -eq 'ConsoleHost') { $Host.UI.WriteErrorLine($line) }
    else { Write-Error -Message $line -ErrorAction Continue }
    exit 2
}

# One step of the stop: its name, then pid / found / alive (a process step) or session_id / database (a
# session step); what does not apply is null. $found and $alive are $true, $false or $null.
function Get-JsonBool($value) { if ($value -eq $null) { 'null' } elseif ($value) { 'true' } else { 'false' } }
function Write-ProcessStep($step, $processId, $found, $alive) {
    '{"stop_step":{"step":' + (Get-JsonText $step) + ',"pid":' + (Get-JsonInt "$processId") + ',"found":' +
        (Get-JsonBool $found) + ',"alive":' + (Get-JsonBool $alive) + ',"session_id":null,"database":null}}'
}
function Write-SessionStep($step, $sessionId, $database) {
    '{"stop_step":{"step":' + (Get-JsonText $step) + ',"pid":null,"found":null,"alive":null,"session_id":' +
        (Get-JsonInt "$sessionId") + ',"database":' + (Get-JsonText "$database") + '}}'
}

$tag = "$($env:DBABRAIN_RUN_TAG)"
if (-not $tag -or $tag -notmatch '^[A-Za-z0-9_.-]+$') {
    Die 'DBABRAIN_RUN_TAG is missing or holds a character outside A-Z a-z 0-9 _ . -'
}

# Children first, then the parent: a parent ended first would orphan its children.
function Get-Tree($id) {
    $tree = @()
    foreach ($child in @(Get-WmiObject Win32_Process -Filter "ParentProcessId=$id" -ErrorAction SilentlyContinue)) {
        $tree += Get-Tree $child.ProcessId
    }
    return $tree + @($id)
}

$runFile = Join-Path (Join-Path ([IO.Path]::GetTempPath()) 'dbabrain_runs') "$tag.pid"
if (Test-Path -LiteralPath $runFile) {
    $text = "$(Get-Content -LiteralPath $runFile | Select-Object -First 1)".Trim()
    $runPid = 0
    [void][int]::TryParse($text, [ref]$runPid)
    Write-ProcessStep 'pid_file' $(if ($runPid -gt 0) { $runPid } else { '' }) $true $null
    $written = (Get-Item -LiteralPath $runFile).LastWriteTime
    $proc = if ($runPid -gt 0 -and $runPid -ne $PID) { Get-Process -Id $runPid -ErrorAction SilentlyContinue } else { $null }
    # A start time that cannot be read is not "before": PowerShell holds $null -le <date> true, and
    # a process this login cannot read (pid 4, System) went down that branch in the first test.
    if ($proc -and $proc.StartTime -and $proc.StartTime -le $written) {
        foreach ($p in (Get-Tree $runPid)) {
            if ($p -eq $PID) { continue }
            & taskkill.exe /PID $p /F > $null 2>&1
            if ($LASTEXITCODE -eq 0) { Write-ProcessStep 'process_killed' $p $null $null }
        }
        Start-Sleep -Seconds 2
        $alive = [bool](Get-Process -Id $runPid -ErrorAction SilentlyContinue)
        Write-ProcessStep 'process_checked' $runPid $null $alive
    } else {
        # Not running, or the number belongs to another process now.
        Write-ProcessStep 'process_checked' $runPid $null $false
    }
    Remove-Item -LiteralPath $runFile -Force -ErrorAction SilentlyContinue
} else {
    Write-ProcessStep 'pid_file' '' $false $null
}

if ("$($env:DB_TYPE)" -eq 'sqlserver') {
    $server = if ($env:MSSQL_SERVER) { $env:MSSQL_SERVER } else { '.' }
    if ($env:MSSQL_PASSWORD) { $env:SQLCMDPASSWORD = $env:MSSQL_PASSWORD }
    $login = if ($env:MSSQL_USER) { @('-U', $env:MSSQL_USER) } else { @('-E') }
    $sqlcmd = Get-Command sqlcmd.exe -ErrorAction SilentlyContinue
    if (-not $sqlcmd) {
        foreach ($candidate in @(
            "$env:ProgramFiles\Microsoft SQL Server\Client SDK\ODBC\170\Tools\Binn\sqlcmd.exe",
            "$env:ProgramFiles\Microsoft SQL Server\Client SDK\ODBC\130\Tools\Binn\sqlcmd.exe",
            "${env:ProgramFiles(x86)}\Microsoft SQL Server\Client SDK\ODBC\170\Tools\Binn\sqlcmd.exe")) {
            if (Test-Path -LiteralPath $candidate) { $sqlcmd = Get-Item -LiteralPath $candidate; break }
        }
    }
    if (-not $sqlcmd) { Die 'sqlcmd.exe not found: the run''s sessions cannot be ended.' }
    $sqlcmdPath = if ($sqlcmd.Source) { $sqlcmd.Source } else { $sqlcmd.FullName }

    # -C exists in sqlcmd 18+ and is required there; older sqlcmd refuses it. Tried both ways.
    function Invoke-Rows($query) {
        foreach ($trust in @(@('-C'), @())) {
            $sqlArgs = @('-S', $server, '-b', '-h', '-1', '-W', '-Q', "SET NOCOUNT ON; $query") + $trust + $login
            $out = & $sqlcmdPath @sqlArgs 2>&1
            if ($LASTEXITCODE -eq 0) { return @($out | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) }
        }
        Die "cannot log in to '$server' to end the run's sessions."
    }
    $find = "SELECT CAST(s.session_id AS varchar(10)) + '|' + ISNULL(DB_NAME(r.database_id), '') " +
            "FROM sys.dm_exec_sessions s LEFT JOIN sys.dm_exec_requests r ON r.session_id = s.session_id " +
            "WHERE s.host_name = 'dbabrain:$tag' AND s.session_id <> @@SPID;"
    foreach ($row in (Invoke-Rows $find)) {
        $spid, $db = $row.Split('|', 2)
        if ($spid -notmatch '^\d+$') { continue }
        [void](Invoke-Rows "KILL $spid;")
        Write-SessionStep 'session_killed' $spid $db
    }
    Start-Sleep -Seconds 3
    foreach ($row in (Invoke-Rows $find)) {
        $spid, $db = $row.Split('|', 2)
        if ($spid -notmatch '^\d+$') { continue }
        Write-SessionStep 'session_left' $spid $db
    }
}

'{"result":{"status":"ok"}}'
