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
rem   * there is no SHA-256 on NT 5: the FILE line carries no sha256, and dbabrain hashes the file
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
rem Exit: 0 on success, non-zero on failure. Prints RESULT=ok only on a completed run.
rem Receipt: FILE<TAB>db=<SID><TAB>type=EXP_DUMP<TAB>size=<n><TAB>sha256=<TAB>verify=passed|failed|not_run
rem   <TAB>encrypted=no<TAB>start=<UTC><TAB>note=...<TAB>host_path=<file><TAB>container=<TAB>path=<file>

setlocal EnableExtensions DisableDelayedExpansion
set "HELPER=%~dpn0.helper.js"
set "PARFILE=%~dpn0.par"
set "OWN_TNS="

for %%V in (ORACLE_BACKUP_METHOD BACKUP_DIR ORACLE_HOME ORACLE_SID NLS_LANG EXP_PARAMS EXP_SQLNET_AUTHENTICATION_SERVICES EXP_USER EXP_PASSWORD EXP_CONNECT_AS EXP_VERIFY RETENTION_DAYS) do (
    if not defined %%V (
        echo RESULT=error reason=%%V is not set 1>&2
        exit /b 2
    )
)
if /i not "%ORACLE_BACKUP_METHOD%"=="exp" (
    echo RESULT=error reason=ORACLE_BACKUP_METHOD must be exp for this export script, got '%ORACLE_BACKUP_METHOD%' - the entry's oracle_backup_method 1>&2
    exit /b 2
)
if not "%BACKUP_LEVEL%"=="0" (
    echo RESULT=error reason=BACKUP_LEVEL must be 0: an export is always whole, got '%BACKUP_LEVEL%' 1>&2
    exit /b 2
)
if defined RETENTION_ONLY_BEFORE (
    rem forfiles cuts by whole days and cannot spare the files written after a moment.
    echo RESULT=error reason=RETENTION_ONLY_BEFORE is not honoured here - this script deletes by age alone 1>&2
    exit /b 2
)
if not "%EXP_CONNECT_AS%"=="sysdba" if not "%EXP_CONNECT_AS%"=="normal" (
    echo RESULT=error reason=EXP_CONNECT_AS must be sysdba or normal, got '%EXP_CONNECT_AS%' 1>&2
    exit /b 2
)
if /i not "%EXP_VERIFY%"=="imp_show" if /i not "%EXP_VERIFY%"=="none" (
    echo RESULT=error reason=EXP_VERIFY must be imp_show or none, got '%EXP_VERIFY%' 1>&2
    exit /b 2
)
echo.%EXP_PARAMS%| findstr /i /r "\<full=y\>" >nul || (
    echo RESULT=error reason=EXP_PARAMS must hold full=y - this script's dump is the whole database's 1>&2
    exit /b 2
)
echo.%EXP_PARAMS% %IMP_VERIFY_PARAMS%| findstr /i "userid= file= log= parfile=" >nul && (
    echo RESULT=error reason=EXP_PARAMS and IMP_VERIFY_PARAMS may not name userid, file, log or parfile - the script sets them 1>&2
    exit /b 2
)
if /i "%EXP_VERIFY%"=="imp_show" if not defined IMP_VERIFY_PARAMS (
    echo RESULT=error reason=IMP_VERIFY_PARAMS is not set - EXP_VERIFY imp_show reads the dump back with it 1>&2
    exit /b 2
)
if not exist "%ORACLE_HOME%\bin\exp.exe" (
    echo RESULT=error reason=no exp.exe under ORACLE_HOME %ORACLE_HOME% 1>&2
    exit /b 2
)

rem A helper in JScript, which every NT 5 has: the UTC time (cmd's %date% and %time% are local and
rem in the regional format; wmic writes UTF-16), the parameter file holding the password (cmd's echo
rem would read & | < > in it), and a file's size above 2 GB.
> "%HELPER%" echo var a=WScript.Arguments;var fso=new ActiveXObject("Scripting.FileSystemObject");
>>"%HELPER%" echo function p(n){return ("0"+n).slice(-2)}
>>"%HELPER%" echo if(a(0)=="stamp"){var d=new Date();var y=d.getUTCFullYear(),m=p(d.getUTCMonth()+1),dd=p(d.getUTCDate()),h=p(d.getUTCHours()),mi=p(d.getUTCMinutes()),s=p(d.getUTCSeconds());WScript.Echo(y+m+dd+"_"+h+mi+s+" "+y+"-"+m+"-"+dd+"T"+h+":"+mi+":"+s+"Z")}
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
del /f /q "%HELPER%" >nul 2>&1
if defined OWN_TNS rmdir /s /q "%OWN_TNS%" >nul 2>&1

echo FILE	db=%ORACLE_SID%	type=EXP_DUMP	size=%SIZE%	sha256=	verify=%VERIFY%	encrypted=no	start=%STARTED%	note=%NOTE%	host_path=%DUMP%	container=	path=%DUMP%
if "%VERIFY%"=="failed" (
    echo RESULT=error reason=imp show=y could not read the dump back - see %LOG% 1>&2
    exit /b 1
)
rem What server-level state this backup holds, said by the script that took it (step 3's message).
echo INSTANCE_METADATA=a full export holds the users, roles, grants and tablespace definitions; no controlfile, spfile or password file
echo RESULT=ok backup_level=0 export=%EXP_NOTE% verify=%VERIFY% retention_days=%RETENTION_DAYS%
exit /b 0

:fail
del /f /q "%PARFILE%" >nul 2>&1
del /f /q "%HELPER%" >nul 2>&1
if defined OWN_TNS rmdir /s /q "%OWN_TNS%" >nul 2>&1
echo RESULT=error reason=%~1 1>&2
goto :eof
