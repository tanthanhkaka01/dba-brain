' OS_EVENTLOG_CRITICAL for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows, items and thresholds as os/windows/012_os_eventlog_critical.ps1,
' read from Win32_NTLogEvent with the time and the ids in the WQL (a whole log is slow to walk):
' - signal:storage / signal:filesystem / signal:hardware / signal:service_crash over the last
'   OS_EVENT_SIGNAL_WINDOW_SECONDS (3600): WARNING from one event, CRITICAL from
'   OS_EVENT_SIGNAL_CRITICAL_COUNT (10); an Error from the WHEA-Logger (none on 2003, which has no WHEA)
'   CRITICAL at once; a service crash (7031 / 7034) whose text holds one of OS_DB_SERVICE_WORDS CRITICAL.
' - System and Application: the count of error events over OS_EVENTLOG_HOURS (24), at most
'   OS_EVENTLOG_MAX_EVENTS (500), LOGGING with the top 3 event ids - context, not a finding.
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

' Provider (lowercase) -> ids, per class. An empty list is every id of the provider.
Dim classNames, classes(3)
classNames = Array("storage", "filesystem", "hardware", "service_crash")
classes(0) = Array(Array("disk", Array(7, 11, 51, 153, 157)), Array("storport", Array(129, 153)), Array("iscsiprt", Array(9, 39, 129)))
classes(1) = Array(Array("ntfs", Array(50, 55, 98, 140)))
classes(2) = Array(Array("whea-logger", Array()))
classes(3) = Array(Array("service control manager", Array(7031, 7034)))
Dim advice(3)
advice(0) = "the storage path is timing out or failing - read the disk, HBA, multipath or the hypervisor datastore before SQL Server reports 833 / 823"
advice(1) = "NTFS met corruption - plan chkdsk; OS_FILESYSTEM_HEALTH says whether the dirty bit is set"
advice(2) = "the hardware reported an error (WHEA) - tell whoever owns the host; uncorrected ones end in a bug check"
advice(3) = "a service terminated unexpectedly - the event names it; SQL Server's own error log says why"

Function ClassOf(source, code)
    Dim c, p, provider, name, ids, k
    ClassOf = -1
    provider = LCase(source)
    For c = 0 To 3
        For Each p In classes(c)
            name = p(0): ids = p(1)
            If provider = name Or Right(provider, Len(name) + 1) = "-" & name Then
                If UBound(ids) < 0 Then
                    ClassOf = c: Exit Function
                End If
                For Each k In ids
                    If CLng(code) = CLng(k) Then
                        ClassOf = c: Exit Function
                    End If
                Next
            End If
        Next
    Next
End Function

Dim wmi, rows, item, signalWindow, criticalCount, dbWords, hours, maxEvents
Dim counts(3), newest(3), named(3), uncorrected, dbCrash, since, idList, query, c, k, w, status, why, key
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
If Err.Number <> 0 Or Not ReadHostClock(wmi) Then
    WScript.Echo "[" & Row("eventlog", "UNKNOWN", "events", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If
signalWindow = Setting("OS_EVENT_SIGNAL_WINDOW_SECONDS", "3600")
criticalCount = Setting("OS_EVENT_SIGNAL_CRITICAL_COUNT", "10")
dbWords = Split(Word("OS_DB_SERVICE_WORDS", "SQL Server,MSSQL,SQLAgent,Oracle,postgresql,MySQL"), ",")
hours = Setting("OS_EVENTLOG_HOURS", "24")
maxEvents = Setting("OS_EVENTLOG_MAX_EVENTS", "500")
rows = ""
For c = 0 To 3
    counts(c) = 0: newest(c) = "": Set named(c) = CreateObject("Scripting.Dictionary")
Next
uncorrected = False: dbCrash = False

since = ToCim(DateAdd("s", -signalWindow, hostNow), hostOffset)
idList = ""
For c = 0 To 3
    Dim p
    For Each p In classes(c)
        For Each k In p(1)
            If idList <> "" Then idList = idList & " OR "
            idList = idList & "EventCode = " & k
        Next
    Next
Next
Err.Clear
Dim queries, q
queries = Array("SELECT SourceName, EventCode, EventType, Message FROM Win32_NTLogEvent WHERE Logfile = 'System' AND TimeGenerated >= '" & since & "' AND (" & idList & ")", _
                "SELECT SourceName, EventCode, EventType, Message FROM Win32_NTLogEvent WHERE Logfile = 'System' AND TimeGenerated >= '" & since & "' AND SourceName = 'Microsoft-Windows-WHEA-Logger'")
For Each q In queries
    For Each item In wmi.ExecQuery(q, , 48)
        c = ClassOf(item.SourceName, item.EventCode)
        ' Errors and warnings only (EventType 1 / 2): Ntfs 98 is also written at Information level as
        ' "the volume is healthy" (seen on Windows 11), which is no signal.
        If c >= 0 And CLng(item.EventType) <= 2 Then
            counts(c) = counts(c) + 1
            If newest(c) = "" Then newest(c) = Excerpt(item.Message)
            key = item.SourceName & "/" & item.EventCode
            named(c)(key) = named(c)(key) + 1
            If c = 2 And CLng(item.EventType) = 1 Then uncorrected = True
            If c = 3 Then
                For Each w In dbWords
                    If Trim(w) <> "" And InStr(1, item.Message & "", Trim(w), vbTextCompare) > 0 Then dbCrash = True
                Next
            End If
        End If
    Next
Next
If Err.Number <> 0 Then
    rows = AddRow(rows, Row("signal:storage", "n/a", "events", "LOGGING", "not read: the System log's signals could not be read here. Error " & Err.Number & ": " & Err.Description))
    Err.Clear
Else
    For c = 0 To 3
        If counts(c) = 0 Then
            rows = AddRow(rows, Row("signal:" & classNames(c), "0", "events", "OK", "No " & classNames(c) & " signal in the System log over the last " & signalWindow & "s."))
        Else
            status = "WARNING": why = ""
            If counts(c) >= criticalCount Then status = "CRITICAL"
            If c = 2 And uncorrected Then
                status = "CRITICAL": why = " An uncorrected hardware error (WHEA Error / Critical) is CRITICAL at once."
            End If
            If c = 3 And dbCrash Then
                status = "CRITICAL": why = " A database service is among them (" & Join(dbWords, " / ") & ")."
            End If
            Dim ids
            ids = ""
            For Each key In named(c).Keys
                If ids <> "" Then ids = ids & "; "
                ids = ids & key & " x" & named(c)(key)
            Next
            rows = AddRow(rows, Row("signal:" & classNames(c), CStr(counts(c)), "events", status, counts(c) & _
                " event(s) in the last " & signalWindow & "s, critical_from=" & criticalCount & ", ids=" & ids & _
                ", newest=" & newest(c) & "." & why & " Next: " & advice(c) & "."))
        End If
    Next
End If

' Each log's error count: context, LOGGING, the newest first as Win32_NTLogEvent returns them.
Dim logName, count, latest, top, tally, best, bestKey, n, truncated
since = ToCim(DateAdd("h", -hours, hostNow), hostOffset)
For Each logName In Split(Word("OS_EVENTLOG_NAMES", "System,Application"), ",")
    logName = Trim(logName)
    Err.Clear
    count = 0: latest = "": Set tally = CreateObject("Scripting.Dictionary")
    For Each item In wmi.ExecQuery("SELECT EventCode, SourceName, TimeGenerated FROM Win32_NTLogEvent WHERE Logfile = '" & logName & _
                                   "' AND EventType = 1 AND TimeGenerated >= '" & since & "'", , 48)
        If count >= maxEvents Then Exit For
        count = count + 1
        If latest = "" Then latest = UtcText(CimUtc(item.TimeGenerated))
        key = "event_id=" & item.EventCode & " source=" & Replace(item.SourceName & "", ",", ";")
        tally(key) = tally(key) + 1
    Next
    If Err.Number <> 0 Then
        rows = AddRow(rows, Row(logName, "n/a", "events", "LOGGING", "not read: the " & logName & " log could not be read here. Error " & Err.Number & ": " & Err.Description))
    ElseIf count = 0 Then
        rows = AddRow(rows, Row(logName, "0", "events", "OK", "No critical or error events in " & logName & " over the last " & hours & " hours."))
    Else
        top = ""
        For n = 1 To 3
            best = 0: bestKey = ""
            For Each key In tally.Keys
                If tally(key) > best Then
                    best = tally(key): bestKey = key
                End If
            Next
            If bestKey = "" Then Exit For
            If top <> "" Then top = top & "; "
            top = top & bestKey & " count=" & best
            tally.Remove bestKey
        Next
        truncated = ", truncated=no"
        If count >= maxEvents Then truncated = ", truncated=yes, cap=" & maxEvents & ", count_is_a_floor=yes (top ranks the newest " & maxEvents & " only)"
        rows = AddRow(rows, Row(logName, CStr(count), "events", "LOGGING", "window_hours=" & hours & ", latest=" & latest & _
            ", top=" & top & truncated & ", graded=no (the signal rows grade)"))
    End If
Next
WScript.Echo "[" & rows & "]"
