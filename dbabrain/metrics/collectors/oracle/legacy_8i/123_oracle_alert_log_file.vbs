' ORACLE_ALERT_LOG_FILE (2.1.0): the alert log of an Oracle instance older than 11g, read as a file on
' a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by cscript on the host.
' Gap 2 of audits/20261211_audit_metrics_oracle_gap.md.
'
' LOG_RECENT_CRITICAL reads the alert log from SQL through v$diag_alert_ext, which exists from 11g;
' before it the log is only a file, so an ORA-600, an ORA-1653 or an ORA-257 on the 8i production
' instances paged nobody. This reads the end of that file, grouped by error, graded as 017 grades:
'
'   ORA-600, 7445, 1578, 1110, 4031, 257, 353, 470, 471, 27102, 19809, 16014, 16038   CRITICAL
'   any other ORA- line in the window                                                   WARNING
'   ORA-1, 1403, 1422, 1476, 942, 904 (an application's own errors)                     left out
'
' One row per error code seen in the last ORACLE_ALERT_LOOKBACK_MINUTES (its count, first and last
' time, the last line), up to ORACLE_ALERT_MAX_ROWS, and always an 'alert_log' row saying which
' file was read, how much of it, and from which time the part read starts - when the window reaches
' further back than the part read, the row says so instead of pretending the window was covered.
'
' Read-only and nothing to set up on the host: the file is opened for reading, nothing is written
' or kept there, and no state carries from one run to the next. Where the log is is configuration,
' with no default (the operator: a field, not a hard-coded path): ORACLE_ALERT_LOG in the target's
' metric_overrides.ORACLE_ALERT_LOG_FILE.collector_env - the file, or its folder (background_dump_dest),
' in which the newest alert*.log or *alrt.log is taken (8i on Windows names it either way). Unset is
' "not configured", a state: one LOGGING row naming the field, never an error.
'
' The timestamp lines are the text alert log's: "Thu Dec 11 10:22:33 2026" (8i to 12.1) and
' "2026-12-11T10:22:33.123456+07:00" (12.2 on). Both are the host's local time, as Now is.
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

Function Setting(name, fallback)
    Dim v
    v = shellEnv(name)
    If Len(Trim(v)) = 0 Then v = fallback
    Setting = v
End Function

Function Stamp(d)
    Stamp = Year(d) & "-" & Right("0" & Month(d), 2) & "-" & Right("0" & Day(d), 2) & " " & _
        Right("0" & Hour(d), 2) & ":" & Right("0" & Minute(d), 2) & ":" & Right("0" & Second(d), 2)
End Function

' The timestamp a line carries, or Empty when it is not a timestamp line.
Function LineTime(text)
    Dim m, months
    LineTime = Empty
    Set m = reClassic.Execute(text)
    If m.Count > 0 Then
        months = "JanFebMarAprMayJunJulAugSepOctNovDec"
        LineTime = DateSerial(CInt(m(0).SubMatches(5)), (InStr(months, m(0).SubMatches(0)) + 2) / 3, _
                              CInt(m(0).SubMatches(1))) + _
                   TimeSerial(CInt(m(0).SubMatches(2)), CInt(m(0).SubMatches(3)), CInt(m(0).SubMatches(4)))
        Exit Function
    End If
    Set m = reIso.Execute(text)
    If m.Count > 0 Then
        LineTime = DateSerial(CInt(m(0).SubMatches(0)), CInt(m(0).SubMatches(1)), CInt(m(0).SubMatches(2))) + _
                   TimeSerial(CInt(m(0).SubMatches(3)), CInt(m(0).SubMatches(4)), CInt(m(0).SubMatches(5)))
    End If
End Function

' ORA-00600 and ORA-600 are one error: the number without its leading zeros.
Function OraNumber(text)
    Dim m
    OraNumber = ""
    Set m = reOra.Execute(text)
    If m.Count > 0 Then OraNumber = CStr(CLng(m(0).SubMatches(0)))
End Function

Function InList(number, list)
    InList = (InStr("," & list & ",", "," & number & ",") > 0)
End Function

Dim shellEnv, fso, reClassic, reIso, reOra
Set shellEnv = CreateObject("WScript.Shell").Environment("PROCESS")
Set fso = CreateObject("Scripting.FileSystemObject")
Set reClassic = New RegExp
reClassic.Pattern = "^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) +(\d{1,2}) (\d{2}):(\d{2}):(\d{2}) (\d{4})\s*$"
Set reIso = New RegExp
reIso.Pattern = "^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})"
Set reOra = New RegExp
reOra.Pattern = "ORA-0*(\d+)"

Const CRITICAL_CODES = "600,7445,1578,1110,4031,257,353,470,471,27102,19809,16014,16038"
Const IGNORED_CODES = "1,1403,1422,1476,942,904"

Dim configured, lookbackMinutes, tailKb, maxRows, path, folder, f, newest
configured = Trim(Setting("ORACLE_ALERT_LOG", ""))
lookbackMinutes = CLng(Setting("ORACLE_ALERT_LOOKBACK_MINUTES", "1440"))
tailKb = CLng(Setting("ORACLE_ALERT_TAIL_KB", "4096"))
maxRows = CLng(Setting("ORACLE_ALERT_MAX_ROWS", "50"))
Err.Clear

If configured = "" Then
    WScript.Echo "[" & Row("alert_log", "NOT_CONFIGURED", "state", "LOGGING", _
        "not configured: set ORACLE_ALERT_LOG (the alert log file, or its background_dump_dest folder) " & _
        "in this target's metrics.metric_overrides.ORACLE_ALERT_LOG_FILE.collector_env") & "]"
    WScript.Quit 0
End If

path = ""
If fso.FileExists(configured) Then
    path = configured
ElseIf fso.FolderExists(configured) Then
    Set folder = fso.GetFolder(configured)
    newest = Empty
    For Each f In folder.Files
        If (LCase(Left(f.Name, 5)) = "alert" Or LCase(Right(f.Name, 8)) = "alrt.log") And LCase(Right(f.Name, 4)) = ".log" Then
            If IsEmpty(newest) Then
                Set newest = f
            ElseIf f.DateLastModified > newest.DateLastModified Then
                Set newest = f
            End If
        End If
    Next
    If Not IsEmpty(newest) Then path = newest.Path
End If
If path = "" Or Err.Number <> 0 Then
    WScript.Echo "[" & Row("alert_log", "NOT_FOUND", "state", "WARNING", _
        "ORACLE_ALERT_LOG=" & configured & " is not a readable file, nor a folder holding alert*.log / *alrt.log" & _
        IIf(Err.Number <> 0, " (error " & Err.Number & ": " & Err.Description & ")", "")) & "]"
    WScript.Quit 0
End If

Function IIf(condition, a, b)
    If condition Then IIf = a Else IIf = b
End Function

Dim size, skipChars, stream, text, current, windowStart, firstStamp, lastStamp, linesRead
Dim counts, firsts, lasts, texts, number, key, stampOfLine
size = fso.GetFile(path).Size
Set stream = fso.OpenTextFile(path, 1, False, 0)
If Err.Number <> 0 Then
    WScript.Echo "[" & Row("alert_log", "UNREADABLE", "state", "WARNING", _
        "could not open " & path & " for reading: error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If
skipChars = size - tailKb * 1024
If skipChars > 0 Then
    stream.Skip skipChars
    If Not stream.AtEndOfStream Then stream.SkipLine   ' the first line read is a partial one
Else
    skipChars = 0
End If

windowStart = DateAdd("n", -lookbackMinutes, Now)
Set counts = CreateObject("Scripting.Dictionary")
Set firsts = CreateObject("Scripting.Dictionary")
Set lasts = CreateObject("Scripting.Dictionary")
Set texts = CreateObject("Scripting.Dictionary")
current = Empty: firstStamp = Empty: lastStamp = Empty: linesRead = 0
Do While Not stream.AtEndOfStream
    text = stream.ReadLine
    linesRead = linesRead + 1
    stampOfLine = LineTime(text)
    If Not IsEmpty(stampOfLine) Then
        current = stampOfLine
        If IsEmpty(firstStamp) Then firstStamp = current
        lastStamp = current
    ElseIf Not IsEmpty(current) Then
        If current >= windowStart Then
            number = OraNumber(text)
            If number <> "" And Not InList(number, IGNORED_CODES) Then
                key = "ORA-" & number
                If counts.Exists(key) Then
                    counts(key) = counts(key) + 1
                Else
                    counts.Add key, 1
                    firsts.Add key, current
                    lasts.Add key, current
                    texts.Add key, ""
                End If
                lasts(key) = current
                texts(key) = Left(Trim(text), 300)
            End If
        End If
    End If
Loop
stream.Close

Dim out, status, shown, coverage, pass
out = ""
shown = 0
' The CRITICAL codes first, so a cap never drops an ORA-600 for a run of ORA-1653.
For Each pass In Array("CRITICAL", "WARNING")
    For Each key In counts.Keys
        number = Mid(key, 5)
        If InList(number, CRITICAL_CODES) Then status = "CRITICAL" Else status = "WARNING"
        If status = pass And shown < maxRows Then
            If out <> "" Then out = out & ","
            out = out & Row(key, CStr(counts(key)), "lines", status, _
                "error=" & key & ", lines=" & counts(key) & ", first=" & Stamp(firsts(key)) & _
                ", last=" & Stamp(lasts(key)) & ", text=" & texts(key))
            shown = shown + 1
        End If
    Next
Next

If IsEmpty(firstStamp) Then
    coverage = ", read_from=none: no timestamp line in the part read"
ElseIf skipChars > 0 And firstStamp > windowStart Then
    coverage = ", read_from=" & Stamp(firstStamp) & " - the part read starts after the window does: raise ORACLE_ALERT_TAIL_KB to cover it"
Else
    coverage = ", read_from=" & Stamp(firstStamp)
End If
If out <> "" Then out = out & ","
out = out & Row("alert_log", CStr(counts.Count), "errors", "OK", _
    "file=" & path & ", size_bytes=" & size & ", tail_bytes_read=" & (size - skipChars) & _
    ", lines_read=" & linesRead & ", window_minutes=" & lookbackMinutes & coverage & _
    ", newest_entry=" & IIf(IsEmpty(lastStamp), "none", Stamp(lastStamp)) & _
    ", errors=" & counts.Count & IIf(counts.Count > shown, ", rows_capped_at=" & maxRows, ""))
WScript.Echo "[" & out & "]"
