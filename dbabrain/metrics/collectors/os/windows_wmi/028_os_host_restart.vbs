' HOST_RESTART for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by cscript
' on the host. The same rows as os/windows/028_os_host_restart.ps1: every start of the host in the last
' OS_RESTART_LOOKBACK_HOURS (24), each one an event row (metric_item restart:<up, UTC>, metric_unit
' event, status CRITICAL, the facts as key=value pairs joined by "; "), and a summary row first.
' Read from Win32_NTLogEvent, the ids in the WQL:
' - up:   Kernel-General 12, else EventLog 6005 (2003 has only this); the current boot is also
'         Win32_OperatingSystem.LastBootUpTime, should the log have been cleared;
' - down: Kernel-General 13, else EventLog 6006 before it: clean; EventLog 6008 or Kernel-Power 41 just
'         after the start: unexpected;
' - by:   the newest USER32 1074 before the start - process, user, reason, type, comment.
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

' A value in a key=value message: no ';' (the pairs' separator), no line breaks.
Function Clean(text)
    Dim t
    t = CStr(text & "")
    t = Replace(Replace(Replace(t, ";", " "), vbCr, " "), vbLf, " ")
    Clean = Trim(t)
End Function

Function Prop(props, n)
    Prop = ""
    If IsArray(props) Then
        If UBound(props) >= n Then Prop = props(n) & ""
    End If
End Function

Function PropCount(props)
    PropCount = 0
    If IsArray(props) Then PropCount = UBound(props) + 1
End Function

Function EventIs(e, code, provider)
    EventIs = (evIds(e) = code And LCase(evProviders(e)) = LCase(provider))
End Function

Dim wmi, item, rows, lookback, nowUtc, since, lastBoot, unreadable, n, i, k, t
Dim evTimes(), evIds(), evProviders(), evProps()
lookback = Setting("OS_RESTART_LOOKBACK_HOURS", "24")
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
For Each item In wmi.ExecQuery("SELECT LastBootUpTime, LocalDateTime FROM Win32_OperatingSystem")
    lastBoot = CimUtc(item.LastBootUpTime): nowUtc = CimUtc(item.LocalDateTime)
    hostNow = CimLocal(item.LocalDateTime): hostOffset = CimOffset(item.LocalDateTime)
Next
If Err.Number <> 0 Or IsEmpty(lastBoot) Then
    WScript.Echo "[" & Row("boot", "UNKNOWN", "summary", "UNKNOWN", Clean("Error " & Err.Number & ": " & Err.Description)) & "]"
    WScript.Quit 0
End If
since = DateAdd("h", -lookback, nowUtc)

' From a day before the window: the shutdown and its 1074 come before the first start in it.
n = 0
ReDim evTimes(0), evIds(0), evProviders(0), evProps(0)
unreadable = ""
For Each item In wmi.ExecQuery("SELECT TimeGenerated, EventCode, SourceName, InsertionStrings FROM Win32_NTLogEvent WHERE Logfile = 'System' AND " & _
        "(EventCode = 12 OR EventCode = 13 OR EventCode = 41 OR EventCode = 1074 OR EventCode = 6005 OR EventCode = 6006 OR EventCode = 6008) AND " & _
        "TimeGenerated >= '" & ToCim(DateAdd("h", -lookback - 24, hostNow), hostOffset) & "'", , 48)
    ReDim Preserve evTimes(n), evIds(n), evProviders(n), evProps(n)
    evTimes(n) = CimUtc(item.TimeGenerated)
    evIds(n) = CLng(item.EventCode)
    evProviders(n) = item.SourceName & ""
    evProps(n) = item.InsertionStrings
    n = n + 1
Next
If Err.Number <> 0 Then
    unreadable = Clean(Err.Description & " (" & Err.Number & ")")
    Err.Clear
    n = 0
End If
' The log answers the newest first; oldest first from here (an insertion sort: a few dozen events).
For i = 1 To n - 1
    For k = i To 1 Step -1
        If evTimes(k) >= evTimes(k - 1) Then Exit For
        t = evTimes(k): evTimes(k) = evTimes(k - 1): evTimes(k - 1) = t
        t = evIds(k): evIds(k) = evIds(k - 1): evIds(k - 1) = t
        t = evProviders(k): evProviders(k) = evProviders(k - 1): evProviders(k - 1) = t
        t = evProps(k): evProps(k) = evProps(k - 1): evProps(k - 1) = t
    Next
Next

' The starts: Kernel-General 12 where the log has any, else EventLog 6005.
Dim boots(), b, kernel, near
b = 0: ReDim boots(0)
kernel = False
For i = 0 To n - 1
    If EventIs(i, 12, "Microsoft-Windows-Kernel-General") Then kernel = True
Next
For i = 0 To n - 1
    If (kernel And EventIs(i, 12, "Microsoft-Windows-Kernel-General")) Or (Not kernel And EventIs(i, 6005, "EventLog")) Then
        ReDim Preserve boots(b): boots(b) = evTimes(i): b = b + 1
    End If
Next
' The current boot, if the log does not hold it. The start event is written seconds after
' LastBootUpTime; two minutes apart is another boot.
near = False
For i = 0 To b - 1
    If Abs(DateDiff("s", boots(i), lastBoot)) <= 120 Then near = True
Next
If Not near Then
    ReDim Preserve boots(b): boots(b) = lastBoot: b = b + 1
    For i = b - 1 To 1 Step -1
        If boots(i) >= boots(i - 1) Then Exit For
        t = boots(i): boots(i) = boots(i - 1): boots(i - 1) = t
    Next
End If

Dim up, previous, stopAt, stopFound, unexpected, asked, pairs, down, count, events
rows = "": count = 0
For i = 0 To b - 1
    up = boots(i)
    If up >= since And up <= nowUtc Then
        previous = DateSerial(1900, 1, 1)
        If i > 0 Then previous = boots(i - 1)
        stopAt = -1: unexpected = -1: asked = -1
        For k = 0 To n - 1
            If evTimes(k) > previous And evTimes(k) <= up Then
                If EventIs(k, 13, "Microsoft-Windows-Kernel-General") Then stopAt = k
                If EventIs(k, 1074, "User32") Then asked = k
            End If
        Next
        ' 6006 only where no Kernel-General 13 stands for the shutdown.
        If stopAt < 0 Then
            For k = 0 To n - 1
                If evTimes(k) > previous And evTimes(k) <= up And EventIs(k, 6006, "EventLog") Then stopAt = k
            Next
        End If
        For k = 0 To n - 1
            If unexpected < 0 And evTimes(k) >= DateAdd("n", -1, up) And evTimes(k) <= DateAdd("n", 15, up) Then
                If EventIs(k, 6008, "EventLog") Or EventIs(k, 41, "Microsoft-Windows-Kernel-Power") Then unexpected = k
            End If
        Next
        pairs = "kind=host"
        If stopAt >= 0 Then
            down = CStr(DateDiff("s", evTimes(stopAt), up))
            pairs = pairs & "; down=" & UtcText(evTimes(stopAt))
        Else
            down = ""
            pairs = pairs & "; down=unknown"
        End If
        pairs = pairs & "; up=" & UtcText(up)
        If down <> "" Then pairs = pairs & "; down_seconds=" & down
        If stopAt >= 0 And unexpected < 0 Then
            pairs = pairs & "; shutdown=clean"
        ElseIf unexpected >= 0 Then
            pairs = pairs & "; shutdown=unexpected"
            If evIds(unexpected) = 6008 And PropCount(evProps(unexpected)) >= 2 Then
                pairs = pairs & "; previous_shutdown=" & Clean(Prop(evProps(unexpected), 0) & " " & Prop(evProps(unexpected), 1))
            Else
                pairs = pairs & "; evidence=Kernel-Power 41 (rebooted without cleanly shutting down)"
            End If
        ElseIf unreadable <> "" Then
            pairs = pairs & "; shutdown=unknown"
        Else
            pairs = pairs & "; shutdown=unknown (no shutdown event in the System log)"
        End If
        If asked >= 0 And PropCount(evProps(asked)) >= 7 Then
            pairs = pairs & "; by=" & Clean(Prop(evProps(asked), 0)) & "; user=" & Clean(Prop(evProps(asked), 6)) & _
                "; reason=" & Clean(Prop(evProps(asked), 2)) & "; type=" & Clean(Prop(evProps(asked), 4))
            If Clean(Prop(evProps(asked), 5)) <> "" Then pairs = pairs & "; comment=" & Clean(Prop(evProps(asked), 5))
            pairs = pairs & "; asked=" & UtcText(evTimes(asked))
        ElseIf unreadable <> "" Then
            pairs = pairs & "; by=not readable: " & unreadable
        Else
            pairs = pairs & "; by=not recorded (no event 1074 before it)"
        End If
        events = AddRow(events, Row("restart:" & UtcText(up), down, "event", "CRITICAL", pairs))
        count = count + 1
    End If
Next
Dim summary, uptime
uptime = DateDiff("s", lastBoot, nowUtc)
summary = "last_boot=" & UtcText(lastBoot) & "; uptime_seconds=" & uptime & "; restarts=" & count & "; lookback_hours=" & lookback
If unreadable <> "" Then summary = summary & "; events=not readable: " & unreadable
rows = Row("boot", CStr(uptime), "summary", "OK", summary)
If events <> "" Then rows = rows & "," & events
WScript.Echo "[" & rows & "]"
