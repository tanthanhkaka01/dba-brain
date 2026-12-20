rem Oracle 8i FULL export on WINDOWS SERVER 2003 - `exp full=y consistent=y`, then `imp show=y`.
rem
rem For a database that cannot be backed up by RMAN while it is open: the Oracle 8i hosts run in
rem NOARCHIVELOG mode, where RMAN needs the database mounted - closed - for the whole backup. An
rem export is taken with the database open; consistent=y makes it one point in time.
rem
rem Runs ON the host, reached over WMI (dbabrain.common.hostcmd with access=wmi): cmd.exe, no
rem PowerShell. Three things on such a host shape this script:
rem   * exp's exit code says nothing - an export that failed to log in returned 0 (2026-12-07). The
rem     verdict is the last line of exp's own log, "Export terminated successfully".
rem   * a process started over WMI has no Windows credentials to hand on, so Oracle's NTS adapter
rem     fails to start (ORA-12640) - for "/ as sysdba" and for a password login alike, because the
rem     host's sqlnet.ora asks for NTS. With EXP_SQLNET_AUTHENTICATION_SERVICES stated (e.g. (NONE))
rem     this script points TNS_ADMIN at a folder of its own holding one sqlnet.ora with that value,
rem     removed when it ends: the host's own files are not touched. "host" keeps the host's. exp then logs in with EXP_USER and EXP_PASSWORD, written to a
rem     parameter file beside this script (only its owner reads %SystemRoot%\Temp) and deleted on
rem     every way out.
rem   * there is no SHA-256 on NT 5: the receipt carries no sha256, and dbabrain hashes the file
rem     over the drive's share as soon as this script has ended (common.filechecksum).
rem
rem Layout, one dump and its log per run (UTC stamp, the Z says so):
rem   %BACKUP_DIR%\<SID>_FULL_<YYYYMMDD_HHMMSS>Z.dmp    the export
rem   %BACKUP_DIR%\<SID>_FULL_<YYYYMMDD_HHMMSS>Z.log    exp's log, then imp's check appended
rem
rem Env (all required unless said): ORACLE_BACKUP_METHOD (exp - the entry's oracle_backup_method, handed
rem   by dbabrain; this script refuses any other), BACKUP_DIR, BACKUP_LEVEL (0 - an export is always whole),
rem   ORACLE_HOME, ORACLE_SID, NLS_LANG (the database's own character set, or exp converts the data),
rem   EXP_PARAMS (the export's own parameters, e.g. full=y consistent=y compress=n statistics=none
rem   buffer=10485760 - full=y required: the dump is the whole database's; userid, file, log and parfile
rem   are this script's), EXP_SQLNET_AUTHENTICATION_SERVICES ((NONE), or host),
rem   EXP_USER, EXP_PASSWORD (from env_secrets), EXP_CONNECT_AS (sysdba - "user/password as sysdba",
rem   the password file's SYS password - or normal), EXP_VERIFY (imp_show - read the whole dump back with
rem   imp show=y, which writes nothing to the database - or none), IMP_VERIFY_PARAMS (imp's parameters
rem   for that read, e.g. full=y show=y buffer=10485760 - required with imp_show), RETENTION_DAYS (dumps older than
rem   this many days are deleted here; 0 deletes none).
rem Exit: 0 on success, non-zero on failure. Prints {"result":{"status":"ok",...}} only on a completed run.
rem Receipt (JSON lines since 2.2, 1.620 - output_script_line): one {"backup_file": ...} line for the dump -
rem   type EXP_DUMP, its size, an empty sha256, imp's verify, its note - then {"result": ...} as the last line;
rem   a refusal or failure prints {"result": {"status": "error", "reason": ...}} on stderr.

setlocal EnableExtensions DisableDelayedExpansion
set "HELPER=%~dpn0.helper.js"
set "PARFILE=%~dpn0.par"
set "OWN_TNS="

rem A helper in JScript, which every NT 5 has: the UTC time (cmd's %date% and %time% are local and
rem in the regional format; wmic writes UTF-16), the parameter file holding the password (cmd's echo
rem would read & | < > in it), and a file's size above 2 GB.
> "%HELPER%" echo var a=WScript.Arguments;var fso=new ActiveXObject("Scripting.FileSystemObject");
>>"%HELPER%" echo function p(n){return ("0"+n).slice(-2)}
>>"%HELPER%" echo if(a(0)=="stamp"){var d=new Date();var y=d.getUTCFullYear(),m=p(d.getUTCMonth()+1),dd=p(d.getUTCDate()),h=p(d.getUTCHours()),mi=p(d.getUTCMinutes()),s=p(d.getUTCSeconds());WScript.Echo(y+m+dd+"_"+h+mi+s+" "+y+"-"+m+"-"+dd+"T"+h+":"+mi+":"+s+"Z")}
rem The receipt is JSON, one compact object per line (2.2, 1.620; dbabrain.lib.script_receipt): neither cmd
rem nor NT 5's JScript 5.6 builds JSON, so the helper prints it - jq the quote, jt a text escaped (a quote, a
rem backslash, every control character), jn a whole number or null (names the parfile branch's j and q do not touch). Written without a double quote, so cmd's
rem quoting never toggles on these lines and each of < | ^ is escaped. Written first: a refusal is JSON too.
>>"%HELPER%" echo var env=new ActiveXObject('WScript.Shell').Environment('PROCESS');function jq(){return String.fromCharCode(34)}
>>"%HELPER%" echo function jt(s){s=String(s);var o=jq();for(var i=0;i^<s.length;i++){var k=s.charCodeAt(i);if(k==34^|^|k==92){o+=String.fromCharCode(92)+s.charAt(i)}else if(k^<32){o+=String.fromCharCode(92)+'u'+('000'+k.toString(16)).slice(-4)}else{o+=s.charAt(i)}}return o+jq()}
>>"%HELPER%" echo function jn(s){return /^^[0-9]+$/.test(String(s))?String(parseInt(String(s),10)):'null'}function kv(k,v){return jq()+k+jq()+':'+v}function obj(k,parts){return '{'+kv(k,'{'+parts.join(',')+'}')+'}'}
>>"%HELPER%" echo if(a(0)=='error'){WScript.Echo(obj('result',[kv('status',jt('error')),kv('reason',jt(env('REASON')))]))}
>>"%HELPER%" echo if(a(0)=='file'){WScript.Echo(obj('backup_file',[kv('db',jt(env('ORACLE_SID'))),kv('type',jt('EXP_DUMP')),kv('size',jn(env('SIZE'))),kv('sha256',jt('')),kv('verify',jt(env('VERIFY'))),kv('encrypted','false'),kv('start',jt(env('STARTED'))),kv('note',jt(env('NOTE'))),kv('host_path',jt(env('DUMP'))),kv('container',jt('')),kv('path',jt(env('DUMP')))]))}
>>"%HELPER%" echo if(a(0)=='ok'){WScript.Echo(obj('result',[kv('status',jt('ok')),kv('level',jt('0')),kv('export',jt(env('EXP_NOTE')=='with warnings'?'warnings':'ok')),kv('verify',jt(env('VERIFY'))),kv('retention_days',jn(env('RETENTION_DAYS'))),kv('instance_metadata',jt(env('INSTANCE_METADATA')))]))}

for %%V in (ORACLE_BACKUP_METHOD BACKUP_DIR ORACLE_HOME ORACLE_SID NLS_LANG EXP_PARAMS EXP_SQLNET_AUTHENTICATION_SERVICES EXP_USER EXP_PASSWORD EXP_CONNECT_AS EXP_VERIFY RETENTION_DAYS) do (
    if not defined %%V (
        call :fail "%%V is not set"
        exit /b 2
    )
)
if /i not "%ORACLE_BACKUP_METHOD%"=="exp" (
    call :fail "ORACLE_BACKUP_METHOD must be exp for this export script, got '%ORACLE_BACKUP_METHOD%' - the entry's oracle_backup_method"
    exit /b 2
)
if not "%BACKUP_LEVEL%"=="0" (
    call :fail "BACKUP_LEVEL must be 0: an export is always whole, got '%BACKUP_LEVEL%'"
    exit /b 2
)
if defined RETENTION_ONLY_BEFORE (
    rem forfiles cuts by whole days and cannot spare the files written after a moment.
    call :fail "RETENTION_ONLY_BEFORE is not honoured here - this script deletes by age alone"
    exit /b 2
)
if not "%EXP_CONNECT_AS%"=="sysdba" if not "%EXP_CONNECT_AS%"=="normal" (
    call :fail "EXP_CONNECT_AS must be sysdba or normal, got '%EXP_CONNECT_AS%'"
    exit /b 2
)
if /i not "%EXP_VERIFY%"=="imp_show" if /i not "%EXP_VERIFY%"=="none" (
    call :fail "EXP_VERIFY must be imp_show or none, got '%EXP_VERIFY%'"
    exit /b 2
)
echo.%EXP_PARAMS%| findstr /i /r "\<full=y\>" >nul || (
    call :fail "EXP_PARAMS must hold full=y - this script's dump is the whole database's"
    exit /b 2
)
echo.%EXP_PARAMS% %IMP_VERIFY_PARAMS%| findstr /i "userid= file= log= parfile=" >nul && (
    call :fail "EXP_PARAMS and IMP_VERIFY_PARAMS may not name userid, file, log or parfile - the script sets them"
    exit /b 2
)
if /i "%EXP_VERIFY%"=="imp_show" if not defined IMP_VERIFY_PARAMS (
    call :fail "IMP_VERIFY_PARAMS is not set - EXP_VERIFY imp_show reads the dump back with it"
    exit /b 2
)
if not exist "%ORACLE_HOME%\bin\exp.exe" (
    call :fail "no exp.exe under ORACLE_HOME %ORACLE_HOME%"
    exit /b 2
)

>>"%HELPER%" echo if(a(0)=="parfile"){var e=new ActiveXObject("WScript.Shell").Environment("PROCESS");var q=String.fromCharCode(34);var u=e("EXP_USER")+"/"+e("EXP_PASSWORD");if(e("EXP_CONNECT_AS")=="sysdba"){u=q+u+" as sysdba"+q}var f=fso.CreateTextFile(a(1),true);f.WriteLine("userid="+u);var w=String(e(a(2))).split(/\s+/);for(var j=0;j^<w.length;j++){if(w[j].length){f.WriteLine(w[j])}}for(var i=3;i^<a.length;i++){f.WriteLine(a(i))}f.Close()}
>>"%HELPER%" echo if(a(0)=="size"){WScript.Echo(fso.FileExists(a(1))?String(fso.GetFile(a(1)).Size):"")}

rem Outside any block: a value such as (NONE) would close one.
if /i "%EXP_SQLNET_AUTHENTICATION_SERVICES%"=="host" goto :sqlnet_set
set "OWN_TNS=%~dpn0.tns"
set "TNS_ADMIN=%~dpn0.tns"
if not exist "%OWN_TNS%\" mkdir "%OWN_TNS%"
> "%OWN_TNS%\sqlnet.ora" echo SQLNET.AUTHENTICATION_SERVICES = %EXP_SQLNET_AUTHENTICATION_SERVICES%
:sqlnet_set

for /f "tokens=1,2" %%A in ('cscript.exe //nologo //E:jscript "%HELPER%" stamp') do (
    set "STAMP=%%A"
    set "STARTED=%%B"
)
if not defined STAMP (
    call :fail "the UTC time could not be read"
    exit /b 1
)
if not exist "%BACKUP_DIR%\" mkdir "%BACKUP_DIR%"
if not exist "%BACKUP_DIR%\" (
    call :fail "BACKUP_DIR %BACKUP_DIR% could not be made"
    exit /b 1
)
set "DUMP=%BACKUP_DIR%\%ORACLE_SID%_FULL_%STAMP%Z.dmp"
set "LOG=%BACKUP_DIR%\%ORACLE_SID%_FULL_%STAMP%Z.log"
echo export %ORACLE_SID% to %DUMP% (started %STARTED%)

cscript.exe //nologo //E:jscript "%HELPER%" parfile "%PARFILE%" EXP_PARAMS "file=%DUMP%" "log=%LOG%"
if not exist "%PARFILE%" (
    call :fail "the parameter file could not be written"
    exit /b 1
)
rem stdin is nul: a refused login makes exp ask again for a username, and under WMI nobody answers
rem - it waited for ever (2026-12-07). With nothing to read it ends, and says why.
"%ORACLE_HOME%\bin\exp.exe" parfile="%PARFILE%" <nul >"%~dpn0.exp.out" 2>&1
del /f /q "%PARFILE%" >nul 2>&1

if not exist "%LOG%" (
    echo ---- exp said:
    type "%~dpn0.exp.out"
    del /f /q "%~dpn0.exp.out" >nul 2>&1
    call :fail "exp wrote no log - it did not start"
    exit /b 1
)
set "EXP_NOTE="
findstr /c:"Export terminated successfully without warnings" "%LOG%" >nul && set "EXP_NOTE=without warnings"
if not defined EXP_NOTE findstr /c:"Export terminated successfully with warnings" "%LOG%" >nul && set "EXP_NOTE=with warnings"
echo ---- exp log, its errors and its end:
findstr /b /c:"EXP-" /c:"ORA-" "%LOG%"
findstr /c:"Export terminated" "%LOG%"
if not defined EXP_NOTE (
    echo ---- exp said:
    type "%~dpn0.exp.out"
)
del /f /q "%~dpn0.exp.out" >nul 2>&1
if not defined EXP_NOTE (
    call :fail "exp did not end successfully - see %LOG%"
    exit /b 1
)

set "SIZE="
for /f %%S in ('cscript.exe //nologo //E:jscript "%HELPER%" size "%DUMP%"') do set "SIZE=%%S"
if not defined SIZE (
    call :fail "exp reported success and wrote no %DUMP%"
    exit /b 1
)

set "VERIFY=not_run"
set "NOTE=exp %EXP_NOTE%"
if /i "%EXP_VERIFY%"=="imp_show" (
    cscript.exe //nologo //E:jscript "%HELPER%" parfile "%PARFILE%" IMP_VERIFY_PARAMS "file=%DUMP%" "log=%LOG%.imp"
    "%ORACLE_HOME%\bin\imp.exe" parfile="%PARFILE%" <nul >nul 2>&1
    del /f /q "%PARFILE%" >nul 2>&1
    set "VERIFY=failed"
    findstr /c:"Import terminated successfully" "%LOG%.imp" >nul 2>&1 && set "VERIFY=passed"
    echo ---- imp show=y, its errors and its end:
    findstr /b /c:"IMP-" /c:"ORA-" "%LOG%.imp"
    findstr /c:"Import terminated" "%LOG%.imp"
    if exist "%LOG%.imp" (
        >>"%LOG%" echo.
        >>"%LOG%" echo ==== imp %IMP_VERIFY_PARAMS%, the dump read back:
        type "%LOG%.imp" >>"%LOG%"
        del /f /q "%LOG%.imp" >nul 2>&1
    )
)
if /i "%EXP_VERIFY%"=="imp_show" set "NOTE=exp %EXP_NOTE%; imp read-back %VERIFY%"
if /i "%EXP_VERIFY%"=="none" set "NOTE=exp %EXP_NOTE%; no read-back (EXP_VERIFY none)"
rem Oracle gives SYS no read-only transaction, so consistent=y holds no point in time for SYS (from
rem 9i exp refuses it, EXP-00105; 8i says nothing). Said in the catalog rather than refused: until an
rem export login exists, SYS is the only one some hosts have.
rem Any login AS SYSDBA is a SYS session, whoever the password file lets in (1.235: a named user).
set "AS_SYS="
if /i "%EXP_USER%"=="sys" set "AS_SYS=1"
if "%EXP_CONNECT_AS%"=="sysdba" set "AS_SYS=1"
rem The note is said only where the job asked for a consistent export it could not have.
set "ASKED_CONSISTENT="
echo.%EXP_PARAMS%| findstr /i /r "\<consistent=y\>" >nul && set "ASKED_CONSISTENT=1"
if defined AS_SYS if defined ASKED_CONSISTENT set "NOTE=%NOTE%; as SYS - consistent=y is not honoured for SYS"

rem Retention: every dump of this SID (and its log) whose last write is RETENTION_DAYS days old or
rem more; 0 deletes none. forfiles ships with Server 2003; it answers 1 when nothing matched.
if not "%RETENTION_DAYS%"=="0" (
    forfiles /p "%BACKUP_DIR%" /m "%ORACLE_SID%_FULL_*Z.dmp" /d -%RETENTION_DAYS% /c "cmd /c echo deleting @path & del /f /q @path" 2>nul
    forfiles /p "%BACKUP_DIR%" /m "%ORACLE_SID%_FULL_*Z.log" /d -%RETENTION_DAYS% /c "cmd /c del /f /q @path" 2>nul
)
if defined OWN_TNS rmdir /s /q "%OWN_TNS%" >nul 2>&1

cscript.exe //nologo //E:jscript "%HELPER%" file
if "%VERIFY%"=="failed" (
    call :fail "imp show=y could not read the dump back - see %LOG%"
    exit /b 1
)
rem What server-level state this backup holds, said by the script that took it (step 3's message): a field of
rem its result (it was an INSTANCE_METADATA= line until 2.2, 1.620).
set "INSTANCE_METADATA=a full export holds the users, roles, grants and tablespace definitions; no controlfile, spfile or password file"
cscript.exe //nologo //E:jscript "%HELPER%" ok
del /f /q "%HELPER%" >nul 2>&1
exit /b 0

:fail
del /f /q "%PARFILE%" >nul 2>&1
if defined OWN_TNS rmdir /s /q "%OWN_TNS%" >nul 2>&1
call :die "%~1"
del /f /q "%HELPER%" >nul 2>&1
goto :eof

rem The refusal as its JSON line, on stderr; the reason goes through the environment, never as an argument.
:die
set "REASON=%~1"
cscript.exe //nologo //E:jscript "%HELPER%" error 1>&2
goto :eof
