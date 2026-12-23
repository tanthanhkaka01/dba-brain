' OS_EVENTLOG_CRITICAL for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows, items and thresholds as os/windows/012_os_eventlog_critical.ps1,
' read from Win32_NTLogEvent with the time and the ids in the WQL (a whole log is slow to walk):
' - signal:storage / signal:filesystem / signal:hardware / signal:service_crash over the last
'   OS_EVENT_SIGNAL_WINDOW_SECONDS (3600): WARNING from one event, CRITICAL from
'   OS_EVENT_SIGNAL_CRITICAL_COUNT (10); an Error from the WHEA-Logger (none on 2003, which has no WHEA)
'   CRITICAL at once; a service crash (7031 / 7034) whose text holds one of OS_DB_SERVICE_WORDS CRITICAL.
' - signal:app_crash, the same grade: Application Error 1000 of the Application log, a program that ended on
'   a fault whoever started it (the Service Control Manager tells only of a service), named with the
'   module it faulted in and the code (Windows 2003 writes the fault's address, no code).
' - A damaged medium does not heal (2.5.0.2; ACME-192-0-2-53, 2026-12-18: 492 disk 7 "has a bad block"
'   on Harddisk2 in a day, SQL Server's read of a backup on F: failing with OS error 23, and every hourly
'   run OK because the storm was more than an hour old): a bad block (disk 7) and an NTFS structure found
'   corrupt (Ntfs 55, 98 at Warning or worse) are LASTING - read again over OS_EVENT_LASTING_WINDOW_SECONDS
'   (86400) in a second query asked by those ids, one is CRITICAL in every run while it is in that window,
'   and those older than the hour are added to the row's value.
' - System and Application: the count of error events over OS_EVENTLOG_HOURS (24), at most
'   OS_EVENTLOG_MAX_EVENTS (500), LOGGING with the top 3 event ids - context, not a finding.
' - A storage signal names the disk the way Windows logged it (\Device\Harddisk2\DR2), which says nothing
'   of F: - so its row names each such disk's lettered volumes, read from the host at run time
'   (Win32_DiskDrive by its Index, its partitions, their logical disks): " disks: Harddisk2 = F:".
'   Nothing about the host is in this file. OS_DISK_VOLUMES_FIXTURE names a JSON object
'   {"<disk index>": ["F:", ...]} that stands for the host's disks in the tests (an index not in it is a
'   disk the host does not list).
' OS_EVENT_FIXTURE names a file of events that stands for the System log's signals in the tests, one per
' line: AgeSeconds (how long ago, 0 when empty), SourceName, EventCode, EventType, Message, tab-separated
' (the PowerShell variant's fixture is JSON, which VBScript cannot parse), and for a crash a sixth field, its
' insertion strings separated by "|"; nothing sets it on a host.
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

' An event's insertion strings as one text ("" when it has none): disk 7's device path is its first, and a
' host whose message DLL is missing has only them.
Function Strings(values)
    Strings = ""
    If IsArray(values) Then Strings = Join(values, " ")
End Function

' "app.exe in module.dll c0000409" from an Application Error 1000's insertion strings: since Windows 2008 0 the
' program, 3 the module, 6 the code; on 2003 0, 2 and 4 (the fault's address). No comma in it.
Function CrashName(values)
    CrashName = "program not named"
    If Not IsArray(values) Then Exit Function
    If UBound(values) >= 6 Then
        CrashName = Excerpt(values(0) & " in " & values(3) & " " & values(6))
    ElseIf UBound(values) >= 4 Then
        CrashName = Excerpt(values(0) & " in " & values(2) & " at " & values(4))
    End If
End Function

' Provider (lowercase) -> ids, per class. An empty list is every id of the provider. The last class is the
' Application log's, the others the System log's.
Dim classNames, classes(4)
classNames = Array("storage", "filesystem", "hardware", "service_crash", "app_crash")
classes(0) = Array(Array("disk", Array(7, 11, 51, 153, 157)), Array("storport", Array(129, 153)), Array("iscsiprt", Array(9, 39, 129)))
classes(1) = Array(Array("ntfs", Array(50, 55, 98, 140)))
classes(2) = Array(Array("whea-logger", Array()))
classes(3) = Array(Array("service control manager", Array(7031, 7034)))
classes(4) = Array(Array("application error", Array(1000)))
Dim advice(4)
advice(0) = "the storage path is timing out or failing - read the disk, HBA, multipath or the hypervisor datastore before SQL Server reports 833 / 823"
advice(1) = "NTFS met corruption - plan chkdsk; OS_FILESYSTEM_HEALTH says whether the dirty bit is set"
advice(2) = "the hardware reported an error (WHEA) - tell whoever owns the host; uncorrected ones end in a bug check"
advice(3) = "a service terminated unexpectedly - the event names it; SQL Server's own error log says why"
advice(4) = "a program ended on a fault - when it keeps crashing read what changed on the host just before the first one (an update; a driver; a new build)"
' What stays broken once logged: a subset of the classes above, read over the lasting window.
Dim lasting(1), lastingAdvice(1)
lasting(0) = Array(Array("disk", Array(7)))
lasting(1) = Array(Array("ntfs", Array(55, 98)))
lastingAdvice(0) = "the disk holds bad blocks and a damaged medium does not heal - move the data off it (SQL Server: DBCC CHECKDB the databases on it) and have the disk replaced"
lastingAdvice(1) = "NTFS found its own structure corrupt and it stays so until chkdsk repairs it - plan chkdsk; OS_FILESYSTEM_HEALTH says whether the dirty bit is set"

Function ClassOf(source, code)
    Dim c, p, provider, name, ids, k
    ClassOf = -1
    provider = LCase(source)
    For c = 0 To 4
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

Function LastingClassOf(source, code)
    Dim c, p, provider, name, k
    LastingClassOf = -1
    provider = LCase(source)
    For c = 0 To 1
        For Each p In lasting(c)
            name = p(0)
            If provider = name Or Right(provider, Len(name) + 1) = "-" & name Then
                For Each k In p(1)
                    If CLng(code) = CLng(k) Then
                        LastingClassOf = c: Exit Function
                    End If
                Next
            End If
        Next
    Next
End Function

Dim wmi, rows, item, signalWindow, criticalCount, dbWords, hours, maxEvents, lastingWindow
Dim crashed
Set crashed = CreateObject("Scripting.Dictionary")
Dim counts(4), newest(4), named(4), uncorrected, dbCrash, since, idList, query, c, k, w, status, why, key
Dim kept(1), older(1), keptNewestAt(1), keptNewest(1), keptNamed(1), lastingRead, lastingOldest, signalSinceUtc, storageDisks
Set storageDisks = CreateObject("Scripting.Dictionary")

' Every \Device\HarddiskN a storage event names - Windows' device naming, not a host's.
Sub NoteDisks(text)
    Dim re, m
    Set re = New RegExp
    re.Pattern = "\\Device\\Harddisk(\d+)\\"
    re.IgnoreCase = True
    re.Global = True
    For Each m In re.Execute(text & "")
        storageDisks(CLng(m.SubMatches(0))) = True
    Next
End Sub

' The JSON fixture's list for disk n: True and its letters, or False when the index is not in it.
Function FixtureVolumes(json, n, letters)
    Dim re, m, inner
    Set re = New RegExp
    re.Pattern = """" & n & """\s*:\s*\[([^\]]*)\]"
    Set m = re.Execute(json)
    FixtureVolumes = m.Count > 0
    If Not FixtureVolumes Then Exit Function
    inner = m(0).SubMatches(0)
    re.Pattern = """([^""]*)"""
    re.Global = True
    For Each m In re.Execute(inner)
        If letters <> "" Then letters = letters & " + "
        letters = letters & m.SubMatches(0)
    Next
End Function

' The host's disk n: True and its lettered volumes, or False when the host lists no disk of that index.
Function HostVolumes(n, letters)
    Dim drive, part, logical
    HostVolumes = False
    ' The keys in double quotes: an object path unescapes \\.\PHYSICALDRIVE2's backslashes only there - in
    ' single quotes the doubled ones are taken as written and WMI answers "not found" (seen on Windows 11).
    For Each drive In wmi.ExecQuery("SELECT DeviceID, Index FROM Win32_DiskDrive WHERE Index = " & n)
        HostVolumes = True
        For Each part In wmi.ExecQuery("ASSOCIATORS OF {Win32_DiskDrive.DeviceID=""" & Replace(drive.DeviceID, "\", "\\") & _
                                       """} WHERE AssocClass = Win32_DiskDriveToDiskPartition")
            For Each logical In wmi.ExecQuery("ASSOCIATORS OF {Win32_DiskPartition.DeviceID=""" & part.DeviceID & _
                                              """} WHERE AssocClass = Win32_LogicalDiskToPartition")
                If InStr(" + " & letters & " + ", " + " & logical.DeviceID & " + ") = 0 Then
                    If letters <> "" Then letters = letters & " + "
                    letters = letters & logical.DeviceID
                End If
            Next
        Next
    Next
End Function

' " disks: Harddisk2 = F:; Harddisk3 = G: + H:" for the disks the storage events named, or "" when they
' named none. Never silent about a read that failed. No comma in it: a metric message is comma-separated
' key=value pairs.
Function DiskNote()
    On Error Resume Next
    Dim keys, i, j, t, n, letters, found, fixture, json, named
    DiskNote = ""
    If storageDisks.Count = 0 Then Exit Function
    keys = storageDisks.Keys
    For i = 0 To UBound(keys) - 1
        For j = i + 1 To UBound(keys)
            If keys(j) < keys(i) Then
                t = keys(i): keys(i) = keys(j): keys(j) = t
            End If
        Next
    Next
    Err.Clear
    fixture = Word("OS_DISK_VOLUMES_FIXTURE", "")
    If fixture <> "" Then json = CreateObject("Scripting.FileSystemObject").OpenTextFile(fixture, 1).ReadAll
    named = ""
    For Each n In keys
        If Err.Number <> 0 Then Exit For
        letters = ""
        If fixture <> "" Then
            found = FixtureVolumes(json, n, letters)
        Else
            found = HostVolumes(n, letters)
        End If
        If named <> "" Then named = named & "; "
        If Not found Then
            named = named & "Harddisk" & n & " = not on this host now"
        ElseIf letters = "" Then
            named = named & "Harddisk" & n & " = no lettered volume"
        Else
            named = named & "Harddisk" & n & " = " & letters
        End If
    Next
    If Err.Number <> 0 Then
        DiskNote = " disks: not read - " & Excerpt("Error " & Err.Number & ": " & Err.Description)
    Else
        DiskNote = " disks: " & Replace(named, ",", ";")
    End If
    Err.Clear
End Function

' The five programs that crashed most, "app.exe in module.dll c0000409 x19; ...": the row is read in a
' message, not a list of a whole host.
Function TopCrashed()
    Dim n, key, best, bestKey
    TopCrashed = ""
    For n = 1 To 5
        best = 0: bestKey = ""
        For Each key In crashed.Keys
            If crashed(key) > best Then
                best = crashed(key): bestKey = key
            End If
        Next
        If best = 0 Then Exit For
        If TopCrashed <> "" Then TopCrashed = TopCrashed & "; "
        TopCrashed = TopCrashed & bestKey & " x" & best
        crashed.Remove bestKey
    Next
End Function

' One event of the signal window.
Sub HourEvent(source, code, etype, message, strings, crash)
    Dim c, key, w
    c = ClassOf(source, code)
    ' Errors and warnings only (EventType 1 / 2): Ntfs 98 is also written at Information level as
    ' "the volume is healthy" (seen on Windows 11), which is no signal.
    If c >= 0 And CLng(etype) <= 2 Then
        counts(c) = counts(c) + 1
        If c = 0 Then NoteDisks message & " " & strings
        If newest(c) = "" Then newest(c) = Excerpt(message)
        key = source & "/" & code
        named(c)(key) = named(c)(key) + 1
        If c = 2 And CLng(etype) = 1 Then uncorrected = True
        If c = 4 Then crashed(crash) = crashed(crash) + 1
        If c = 3 Then
            For Each w In dbWords
                If Trim(w) <> "" And InStr(1, message & "", Trim(w), vbTextCompare) > 0 Then dbCrash = True
            Next
        End If
    End If
End Sub

' One event of the lasting window (tg its TimeGenerated); False once maxEvents have been read, the
' newest first, so a count past it is a floor.
Function LastingEvent(source, code, etype, message, strings, tg)
    Dim c, key, t
    LastingEvent = lastingRead < maxEvents
    If Not LastingEvent Then Exit Function
    lastingRead = lastingRead + 1
    t = CimUtc(tg)
    If IsEmpty(lastingOldest) Then
        lastingOldest = t
    ElseIf t < lastingOldest Then
        lastingOldest = t
    End If
    c = LastingClassOf(source, code)
    ' The same levels as the hour: Ntfs 98's "the volume is healthy" is Information.
    If c < 0 Or CLng(etype) > 2 Then Exit Function
    kept(c) = kept(c) + 1
    If c = 0 Then NoteDisks message & " " & strings
    If IsEmpty(keptNewestAt(c)) Then
        keptNewestAt(c) = t: keptNewest(c) = Excerpt(message)
    ElseIf t > keptNewestAt(c) Then
        keptNewestAt(c) = t: keptNewest(c) = Excerpt(message)
    End If
    key = source & "/" & code
    keptNamed(c)(key) = keptNamed(c)(key) + 1
    If t < signalSinceUtc Then older(c) = older(c) + 1
End Function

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
lastingWindow = Setting("OS_EVENT_LASTING_WINDOW_SECONDS", "86400")
rows = ""
For c = 0 To 4
    counts(c) = 0: newest(c) = "": Set named(c) = CreateObject("Scripting.Dictionary")
Next
For c = 0 To 1
    kept(c) = 0: older(c) = 0: keptNewestAt(c) = Empty: keptNewest(c) = "": Set keptNamed(c) = CreateObject("Scripting.Dictionary")
Next
uncorrected = False: dbCrash = False: lastingRead = 0: lastingOldest = Empty
signalSinceUtc = DateAdd("n", -hostOffset, DateAdd("s", -signalWindow, hostNow))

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
Dim lastingIds, lastingSince, fixture, stream, line, f, age, crash
lastingIds = ""
For c = 0 To 1
    For Each p In lasting(c)
        For Each k In p(1)
            If lastingIds <> "" Then lastingIds = lastingIds & " OR "
            lastingIds = lastingIds & "EventCode = " & k
        Next
    Next
Next
lastingSince = ToCim(DateAdd("s", -lastingWindow, hostNow), hostOffset)
fixture = Word("OS_EVENT_FIXTURE", "")
Err.Clear
Dim queries, q
If fixture <> "" Then
    Set stream = CreateObject("Scripting.FileSystemObject").OpenTextFile(fixture, 1)
    Do While Not stream.AtEndOfStream
        line = stream.ReadLine
        If Trim(line) <> "" Then
            f = Split(line, vbTab)
            age = 0
            If Trim(f(0)) <> "" Then age = CDbl(f(0))
            crash = ""
            If UBound(f) >= 5 Then crash = CrashName(Split(f(5), "|"))
            If age <= signalWindow Then HourEvent f(1), f(2), f(3), f(4), "", crash
            If age <= lastingWindow Then LastingEvent f(1), f(2), f(3), f(4), "", ToCim(DateAdd("s", -age, hostNow), hostOffset)
        End If
    Loop
    stream.Close
Else
    queries = Array("SELECT SourceName, EventCode, EventType, Message, InsertionStrings FROM Win32_NTLogEvent WHERE Logfile = 'System' AND TimeGenerated >= '" & since & "' AND (" & idList & ")", _
                    "SELECT SourceName, EventCode, EventType, Message, InsertionStrings FROM Win32_NTLogEvent WHERE Logfile = 'System' AND TimeGenerated >= '" & since & "' AND SourceName = 'Microsoft-Windows-WHEA-Logger'", _
                    "SELECT SourceName, EventCode, EventType, Message, InsertionStrings FROM Win32_NTLogEvent WHERE Logfile = 'Application' AND TimeGenerated >= '" & since & "' AND SourceName = 'Application Error' AND EventCode = 1000")
    For Each q In queries
        For Each item In wmi.ExecQuery(q, , 48)
            HourEvent item.SourceName, item.EventCode, item.EventType, item.Message, Strings(item.InsertionStrings), CrashName(item.InsertionStrings)
        Next
    Next
    ' Asked by id over the day, so no other event crowds a bad block out of the newest maxEvents.
    For Each item In wmi.ExecQuery("SELECT SourceName, EventCode, EventType, Message, InsertionStrings, TimeGenerated FROM Win32_NTLogEvent WHERE Logfile = 'System' AND TimeGenerated >= '" & _
                                   lastingSince & "' AND (" & lastingIds & ")", , 48)
        If Not LastingEvent(item.SourceName, item.EventCode, item.EventType, item.Message, Strings(item.InsertionStrings), item.TimeGenerated) Then Exit For
    Next
End If
If Err.Number <> 0 Then
    rows = AddRow(rows, Row("signal:storage", "n/a", "events", "LOGGING", "not read: the event logs' signals could not be read here. Error " & Err.Number & ": " & Err.Description))
    Err.Clear
Else
    Dim lastingNote, keptIds, floor, total, disksText, sourceLog
    For c = 0 To 4
        sourceLog = "System"
        If c = 4 Then sourceLog = "Application"
        ' Which volumes the disks these events name hold - said once, after the first excerpt the row prints.
        disksText = ""
        If c = 0 Then disksText = DiskNote()
        ' The lasting ones over their own window; those older than the hour are added to the value.
        lastingNote = "": total = counts(c)
        If c <= 1 Then
            If kept(c) > 0 Then
                keptIds = ""
                For Each key In keptNamed(c).Keys
                    If keptIds <> "" Then keptIds = keptIds & "; "
                    keptIds = keptIds & key & " x" & keptNamed(c)(key)
                Next
                floor = ""
                ' A capped read is not the window: it says how far back the events it did read go.
                If lastingRead >= maxEvents Then floor = " (at least: the newest " & maxEvents & " read, back to " & UtcText(lastingOldest) & ")"
                lastingNote = " Lasting: " & kept(c) & " event(s)" & floor & " in the last " & lastingWindow & "s, ids=" & keptIds & _
                    ", newest_at=" & UtcText(keptNewestAt(c)) & " " & keptNewest(c)
                If counts(c) = 0 Then lastingNote = lastingNote & disksText
                lastingNote = lastingNote & " - CRITICAL while one is in that window. Next: " & _
                    lastingAdvice(c) & "."
                total = counts(c) + older(c)
            End If
        End If
        If counts(c) = 0 And lastingNote = "" Then
            rows = AddRow(rows, Row("signal:" & classNames(c), "0", "events", "OK", "No " & classNames(c) & " signal in the " & sourceLog & " log over the last " & signalWindow & "s."))
        ElseIf counts(c) = 0 Then
            ' A lasting event inside the hour the hour's own read missed (written between the two reads)
            ' is still one: the value is never 0 on a CRITICAL row.
            If total = 0 Then total = kept(c)
            rows = AddRow(rows, Row("signal:" & classNames(c), CStr(total), "events", "CRITICAL", "0 event(s) in the last " & _
                signalWindow & "s." & lastingNote))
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
            If c = 4 Then ids = ids & ", crashed=" & TopCrashed()
            If lastingNote <> "" Then status = "CRITICAL"
            rows = AddRow(rows, Row("signal:" & classNames(c), CStr(total), "events", status, counts(c) & _
                " event(s) in the last " & signalWindow & "s, critical_from=" & criticalCount & ", ids=" & ids & _
                ", newest=" & newest(c) & disksText & "." & why & " Next: " & advice(c) & "." & lastingNote))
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
