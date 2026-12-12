' OS_MEMORY_PRESSURE for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows, items and thresholds as os/windows/021_os_memory_pressure.ps1:
' - swapping: Memory\Pages/sec from Win32_PerfRawData_PerfOS_Memory read twice OS_SAMPLE_SECONDS (2)
'   apart, over the counters' own clock, WARNING at OS_PAGES_WARN_PER_SEC (1000);
' - commit_charge: committed over the commit limit, WARNING at OS_COMMIT_WARN_PERCENT (90);
' - low_memory_events: Resource-Exhaustion-Detector 2004 over OS_OOM_WINDOW_SECONDS (3600) - Windows
'   Server 2003 has no such provider, so 0 there;
' - available_mb: WARNING below OS_AVAILABLE_MB_WARN (256);
' - free_system_ptes: WARNING below OS_FREE_PTES_WARN (5000), the pools in the message - the 32-bit
'   kernels of these hosts are the ones that run out; asked apart, so a build without the counter
'   loses that row only.
' No low_memory row: QueryMemoryResourceNotification is a kernel32 call VBScript cannot make.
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

Dim wmi, item, rows, sampleSeconds, pagesWarn, commitWarn, window, availableWarn, ptesWarn
Dim tsA, inA, outA, tsB, inB, outB, freq, committed, limit, available, seconds, pagesIn, pagesOut, pages, percent, status
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
sampleSeconds = Setting("OS_SAMPLE_SECONDS", "2")
pagesWarn = Setting("OS_PAGES_WARN_PER_SEC", "1000")
commitWarn = Setting("OS_COMMIT_WARN_PERCENT", "90")
window = Setting("OS_OOM_WINDOW_SECONDS", "3600")
availableWarn = Setting("OS_AVAILABLE_MB_WARN", "256")
ptesWarn = Setting("OS_FREE_PTES_WARN", "5000")
rows = ""
Const MEMORY_QUERY = "SELECT PagesInputPersec, PagesOutputPersec, CommittedBytes, CommitLimit, AvailableMBytes, Timestamp_PerfTime, Frequency_PerfTime FROM Win32_PerfRawData_PerfOS_Memory"
For Each item In wmi.ExecQuery(MEMORY_QUERY)
    tsA = CDbl(item.Timestamp_PerfTime): inA = CDbl(item.PagesInputPersec): outA = CDbl(item.PagesOutputPersec)
Next
WScript.Sleep sampleSeconds * 1000
For Each item In wmi.ExecQuery(MEMORY_QUERY)
    tsB = CDbl(item.Timestamp_PerfTime): inB = CDbl(item.PagesInputPersec): outB = CDbl(item.PagesOutputPersec)
    freq = CDbl(item.Frequency_PerfTime): committed = CDbl(item.CommittedBytes): limit = CDbl(item.CommitLimit)
    available = CDbl(item.AvailableMBytes)
Next
If Err.Number <> 0 Or IsEmpty(tsB) Or IsEmpty(tsA) Then
    If InStr(1, Err.Description, "Invalid class", vbTextCompare) > 0 Or Err.Number = &H80041010 Then
        WScript.Echo "[" & Row("memory_perf_counters", "UNAVAILABLE", "status", "LOGGING", _
            "The PerfOS memory counters could not be read, so memory pressure was not measured this time. A " & _
            "MONITORING gap on the host. wmi_class=Win32_PerfRawData_PerfOS_Memory, error=" & Err.Description) & "]"
    Else
        WScript.Echo "[" & Row("swapping", "UNKNOWN", "pages/s", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    End If
    WScript.Quit 0
End If

' Pages/sec is a counter: its raw value only grows, and the rate is its difference over the
' sample's own clock (Timestamp_PerfTime ticks at Frequency_PerfTime).
If freq < 1 Then freq = 1
seconds = (tsB - tsA) / freq
If seconds <= 0 Then seconds = sampleSeconds
If seconds <= 0 Then seconds = 1
pagesIn = (inB - inA) / seconds: If pagesIn < 0 Then pagesIn = 0
pagesOut = (outB - outA) / seconds: If pagesOut < 0 Then pagesOut = 0
pages = pagesIn + pagesOut
status = "OK": If pages >= pagesWarn Then status = "WARNING"
rows = AddRow(rows, Row("swapping", Num(pages), "pages/s", status, "swapping=" & Num(pages) & " pages/s (in=" & Num(pagesIn) & _
    "; out=" & Num(pagesOut) & ") over " & Num(seconds) & "s - Memory\Pages/sec, hard faults incl. mapped files, warn_at=" & pagesWarn))

If limit > 0 Then
    percent = committed * 100 / limit
    status = "OK": If percent >= commitWarn Then status = "WARNING"
    rows = AddRow(rows, Row("commit_charge", Num(percent), "percent", status, "commit_charge=" & Num(percent) & "% (committed_gb=" & _
        Num(committed / 1073741824) & " of commit_limit_gb=" & Num(limit / 1073741824) & "; RAM + page files), warn_at=" & commitWarn & "%"))
End If

' Resource-Exhaustion-Detector came with Windows Server 2008: on 2003 the query answers nothing.
Dim events, eventsFailed
events = 0
If ReadHostClock(wmi) Then
    Err.Clear
    For Each item In wmi.ExecQuery("SELECT EventCode FROM Win32_NTLogEvent WHERE Logfile = 'System' AND EventCode = 2004 AND " & _
            "SourceName = 'Microsoft-Windows-Resource-Exhaustion-Detector' AND TimeGenerated >= '" & _
            ToCim(DateAdd("s", -window, hostNow), hostOffset) & "'", , 48)
        events = events + 1
    Next
    eventsFailed = (Err.Number <> 0)
Else
    eventsFailed = True
End If
If eventsFailed Then
    rows = AddRow(rows, Row("low_memory_events", "n/a", "events", "LOGGING", "not read: the System log cannot be read here, low memory events not counted. Error " & _
        Err.Number & ": " & Err.Description))
    Err.Clear
Else
    status = "OK": If events > 0 Then status = "WARNING"
    rows = AddRow(rows, Row("low_memory_events", CStr(events), "events", status, "low_memory_events=" & events & " in the last " & window & _
        "s (Resource-Exhaustion-Detector 2004: a low virtual memory condition, the event names the processes that used the most)"))
End If

status = "OK": If available < availableWarn Then status = "WARNING"
rows = AddRow(rows, Row("available_mb", CStr(Round(available, 0)), "MB", status, "available_mb=" & Round(available, 0) & ", warn_below=" & availableWarn))

' Asked apart: a property the build lacks fails the whole query it is in.
Dim ptes, nonpaged, paged
Err.Clear
For Each item In wmi.ExecQuery("SELECT FreeSystemPageTableEntries, PoolNonpagedBytes, PoolPagedBytes FROM Win32_PerfRawData_PerfOS_Memory")
    ptes = CDbl(item.FreeSystemPageTableEntries): nonpaged = CDbl(item.PoolNonpagedBytes): paged = CDbl(item.PoolPagedBytes)
Next
If Err.Number <> 0 Or IsEmpty(ptes) Then
    rows = AddRow(rows, Row("free_system_ptes", "n/a", "entries", "LOGGING", "not read: Free System Page Table Entries could not be read here. Error " & _
        Err.Number & ": " & Err.Description))
    Err.Clear
Else
    ' A uint32 reaches VBScript as a signed Long: past 2^31 (a 64-bit kernel) it reads negative.
    If ptes < 0 Then ptes = ptes + 4294967296
    status = "OK": If ptes < ptesWarn Then status = "WARNING"
    rows = AddRow(rows, Row("free_system_ptes", CStr(ptes), "entries", status, "free_system_ptes=" & ptes & ", warn_below=" & ptesWarn & _
        ", pool_nonpaged_mb=" & Num(nonpaged / 1048576) & ", pool_paged_mb=" & Num(paged / 1048576) & " (pools not graded)"))
End If
WScript.Echo "[" & rows & "]"
