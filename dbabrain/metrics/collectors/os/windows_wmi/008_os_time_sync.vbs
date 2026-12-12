' OS_TIME_SYNC for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by cscript
' on the host. The same rows, items and thresholds as os/windows/008_os_time_sync.ps1:
' - time_sync: the source "w32tm /query /status" names, a free-running clock (Local CMOS Clock)
'   WARNING, its stratum in the message. 2003's w32tm has no /query (it came with 2008): there the
'   source is read from the W32Time service's own settings (Parameters\Type and NtpServer), and
'   Type NoSync - nothing keeps this clock - is the free-running case;
' - last_sync_age: hours since "Last Successful Sync Time", WARNING above OS_TIME_SYNC_MAX_AGE_HOURS
'   (24); 2003 records that time nowhere that can be read, so the row says it was not read;
' - time_service_events: W32Time (2003) / Microsoft-Windows-Time-Service warnings and errors in the
'   System log over OS_TIME_EVENT_WINDOW_SECONDS (3600), LOGGING with their ids, not graded.
Option Explicit
On Error Resume Next

Function J(s)
    Dim r, i, c, code
    r = ""
    s = CStr(s)
    For i = 1 To Len(s)
        c = Mid(s, i, 1)
        code = AscW(c) And &HFFFF&
        If c = """" Then
            r = r & "\"""
        ElseIf c = "\" Then
            r = r & "\\"
        ElseIf code < 32 Or code > 126 Then
            r = r & "\u" & Right("0000" & Hex(code), 4)
        Else
            r = r & c
        End If
    Next
    J = """" & r & """"
End Function

Function Row(item, value, unit, status, message)
    Row = "{""metric_item"":" & J(item) & ",""metric_value"":" & J(value) & ",""metric_unit"":" & J(unit) & _
          ",""status"":" & J(status) & ",""message"":" & J(message) & "}"
End Function

' CStr follows the host's locale; a decimal comma is not a number to the reader of the row.
Function Num(x)
    Num = Replace(CStr(Round(CDbl(x), 2)), ",", ".")
End Function

' A number from the environment the collector hands the script, else its default (the guard holds
' the default written here to metric_definitions.json).
Function Setting(name, fallback)
    Dim value
    value = CreateObject("WScript.Shell").Environment("PROCESS")(name)
    If value = "" Then
        Setting = CDbl(fallback)
    Else
        Setting = CDbl(Replace(value, ",", "."))
        If Err.Number <> 0 Then
            Err.Clear
            Setting = CDbl(fallback)
        End If
    End If
End Function

' A word (a list) from the environment, else its default.
Function Word(name, fallback)
    Word = CreateObject("WScript.Shell").Environment("PROCESS")(name)
    If Word = "" Then Word = fallback
End Function

Function AddRow(rows, r)
    If rows = "" Then
        AddRow = r
    Else
        AddRow = rows & "," & r
    End If
End Function

' A CIM datetime (20261119095845.375000+420: local time, then the offset from UTC in minutes).
Function CimLocal(text)
    CimLocal = DateSerial(CInt(Mid(text, 1, 4)), CInt(Mid(text, 5, 2)), CInt(Mid(text, 7, 2))) + _
               TimeSerial(CInt(Mid(text, 9, 2)), CInt(Mid(text, 11, 2)), CInt(Mid(text, 13, 2)))
End Function

Function CimOffset(text)
    CimOffset = CInt(Mid(text, 22, 4))
End Function

' The same moment in UTC, as a date value.
Function CimUtc(text)
    CimUtc = DateAdd("n", -CimOffset(text), CimLocal(text))
End Function

Function Two(n)
    Two = Right("0" & n, 2)
End Function

Function UtcText(d)
    UtcText = Year(d) & "-" & Two(Month(d)) & "-" & Two(Day(d)) & "T" & Two(Hour(d)) & ":" & Two(Minute(d)) & ":" & Two(Second(d)) & "Z"
End Function

' A local date as a CIM datetime with the host's offset, for a WQL comparison on TimeGenerated.
Function ToCim(d, offset)
    Dim sign
    sign = "+"
    If offset < 0 Then sign = "-"
    ToCim = Year(d) & Two(Month(d)) & Two(Day(d)) & Two(Hour(d)) & Two(Minute(d)) & Two(Second(d)) & ".000000" & _
            sign & Right("000" & Abs(offset), 3)
End Function

' The host's clock, local, and its offset, from WMI - the same clock TimeGenerated is written in.
Dim hostNow, hostOffset
Function ReadHostClock(wmi)
    Dim item
    For Each item In wmi.ExecQuery("SELECT LocalDateTime FROM Win32_OperatingSystem")
        hostNow = CimLocal(item.LocalDateTime)
        hostOffset = CimOffset(item.LocalDateTime)
    Next
    ReadHostClock = Not IsEmpty(hostNow)
End Function

' Free text for a key=value message: no commas, no line breaks, cut to 180.
Function Excerpt(text)
    Dim t
    t = CStr(text & "")
    t = Replace(Replace(Replace(Replace(t, vbCrLf, " "), vbCr, " "), vbLf, " "), vbTab, " ")
    t = Replace(t, ",", ";")
    Do While InStr(t, "  ") > 0
        t = Replace(t, "  ", " ")
    Loop
    t = Trim(t)
    If t = "" Then t = "none"
    If Len(t) > 180 Then t = Left(t, 180) & "..."
    Excerpt = t
End Function

Function Clean(text)
    Clean = Trim(Replace(Replace(Replace(text & "", vbCr, " "), vbLf, " "), ",", ";"))
End Function

Function LineAfter(text, label)
    Dim line
    LineAfter = ""
    For Each line In Split(Replace(text, vbCr, ""), vbLf)
        If Left(line, Len(label)) = label Then
            LineAfter = Trim(Mid(line, Len(label) + 1))
            Exit Function
        End If
    Next
End Function

Dim shell, wmi, item, rows, maxAge, window, w32tm, exec, output, exitCode, started, source, status, message, stratum
Dim freeRunning, queried, syncText, ageHours, regType, regServer, why
maxAge = Setting("OS_TIME_SYNC_MAX_AGE_HOURS", "24")
window = Setting("OS_TIME_EVENT_WINDOW_SECONDS", "3600")
rows = ""
Set shell = CreateObject("WScript.Shell")
' By its full path: a process started over WMI may have no PATH to System32.
w32tm = shell.ExpandEnvironmentStrings("%SystemRoot%") & "\system32\w32tm.exe"
If CreateObject("Scripting.FileSystemObject").FileExists(w32tm) = False Then w32tm = "w32tm"
Set exec = shell.Exec("""" & w32tm & """ /query /status")
If Err.Number <> 0 Then
    output = "w32tm could not be started: " & Err.Description
    exitCode = -1
    Err.Clear
Else
    output = exec.StdOut.ReadAll() & exec.StdErr.ReadAll()
    started = Timer
    Do While exec.Status = 0 And Timer - started < 15
        WScript.Sleep 100
    Loop
    exitCode = exec.ExitCode
End If
source = LineAfter(output, "Source:")
queried = (exitCode = 0 And source <> "")

If queried Then
    status = "OK"
    freeRunning = (InStr(1, source, "Local CMOS Clock", vbTextCompare) > 0 Or InStr(1, source, "Free-running System Clock", vbTextCompare) > 0)
    If freeRunning Then
        status = "WARNING"
        message = "Windows time source is " & source & " - no time server keeps this clock; only its own hardware; point it at the domain hierarchy (w32tm /config /syncfromflags:domhier /update)."
    Else
        message = "Windows time source is " & source & "."
    End If
Else
    ' 2003: w32tm answers /query with its usage. The service's settings say what it is told to follow.
    regType = shell.RegRead("HKLM\SYSTEM\CurrentControlSet\Services\W32Time\Parameters\Type")
    regServer = shell.RegRead("HKLM\SYSTEM\CurrentControlSet\Services\W32Time\Parameters\NtpServer")
    If Err.Number <> 0 Or regType = "" Then
        Err.Clear
        source = "UNKNOWN": status = "WARNING": freeRunning = False
        message = "Windows time source is UNKNOWN. w32tm exit=" & exitCode & "; output: " & Left(Clean(output), 400) & _
            " (the W32Time Parameters\Type setting could not be read either)"
    Else
        Select Case UCase(regType)
            Case "NOSYNC"
                source = "Free-running System Clock": freeRunning = True: status = "WARNING"
                message = "Windows time source is " & source & " (W32Time Type=NoSync) - no time server keeps this clock; only its own hardware; point it at the domain hierarchy (w32time Type=NT5DS)."
            Case "NT5DS", "ALLSYNC"
                source = "domain hierarchy (W32Time Type=" & regType & ")": freeRunning = False: status = "OK"
                message = "Windows time source is " & source & ". read_from=registry (w32tm /query does not exist on this Windows)"
            Case Else
                source = Clean(regServer): freeRunning = False: status = "OK"
                If source = "" Then
                    source = "UNKNOWN": status = "WARNING"
                End If
                message = "Windows time source is " & source & " (W32Time Type=" & regType & "). read_from=registry (w32tm /query does not exist on this Windows)"
        End Select
    End If
End If
stratum = LineAfter(output, "Stratum:")
If stratum <> "" Then message = message & " stratum=" & Clean(stratum)
rows = AddRow(rows, Row("time_sync", source, "status", status, message))

If queried And Not freeRunning Then
    syncText = LineAfter(output, "Last Successful Sync Time:")
    If syncText <> "" Then
        ' w32tm writes the time in the host's own locale and zone, which is what CDate reads it in.
        ageHours = Round(DateDiff("s", CDate(syncText), Now) / 3600, 2)
        If Err.Number <> 0 Then
            Err.Clear
            rows = AddRow(rows, Row("last_sync_age", "n/a", "hours", "LOGGING", "not read: w32tm gave the last sync as '" & Clean(syncText) & "'; which is not a time"))
        Else
            status = "OK": If ageHours > maxAge Then status = "WARNING"
            rows = AddRow(rows, Row("last_sync_age", Num(ageHours), "hours", status, "last_successful_sync=" & Clean(syncText) & _
                ", age_hours=" & Num(ageHours) & ", warn_above_hours=" & maxAge & ", source=" & Clean(source)))
        End If
    End If
ElseIf Not queried And Not freeRunning Then
    rows = AddRow(rows, Row("last_sync_age", "n/a", "hours", "LOGGING", "not read: w32tm /query does not exist on this Windows (2003) and nothing else records the last successful sync"))
End If

' Time service warnings and errors (EventType 2 / 1): W32Time on 2003, Microsoft-Windows-Time-Service after.
Dim count, ids, key
Set ids = CreateObject("Scripting.Dictionary")
count = 0
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
If ReadHostClock(wmi) Then
    Err.Clear
    For Each item In wmi.ExecQuery("SELECT EventCode FROM Win32_NTLogEvent WHERE Logfile = 'System' AND (SourceName = 'W32Time' OR " & _
            "SourceName = 'Microsoft-Windows-Time-Service') AND EventType <= 2 AND TimeGenerated >= '" & _
            ToCim(DateAdd("s", -window, hostNow), hostOffset) & "'", , 48)
        If count >= 100 Then Exit For
        count = count + 1
        ids(CStr(item.EventCode)) = ids(CStr(item.EventCode)) + 1
    Next
End If
If Err.Number <> 0 Or IsEmpty(hostNow) Then
    rows = AddRow(rows, Row("time_service_events", "n/a", "events", "LOGGING", "not read: the System log cannot be read here. Error " & Err.Number & ": " & Err.Description))
Else
    message = "time_service_events=" & count & " in the last " & window & "s"
    If count > 0 Then
        message = message & ", ids="
        Dim first
        first = True
        For Each key In ids.Keys
            If Not first Then message = message & "; "
            message = message & key & " x" & ids(key)
            first = False
        Next
    End If
    status = "OK": If count > 0 Then status = "LOGGING"
    rows = AddRow(rows, Row("time_service_events", CStr(count), "events", status, message & " (Time-Service warnings and errors; not graded)"))
End If
WScript.Echo "[" & rows & "]"
