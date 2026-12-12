' OS_DISK_LATENCY for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows, items and thresholds as os/windows/022_os_disk_latency.ps1: one
' row per volume (Win32_PerfRawData_PerfDisk_LogicalDisk; _Total and letterless HarddiskVolumeN left
' out) from two reads OS_SAMPLE_SECONDS (2) apart. "Avg. Disk sec/Read" is an average timer:
'   ms per read = (d AvgDisksecPerRead / Frequency_PerfTime) / d AvgDisksecPerRead_Base * 1000.
' Reads and writes graded apart, each once the sample held OS_DISK_MIN_IOS (10) of its kind: WARNING at
' OS_DISK_AWAIT_WARN_MS (20), CRITICAL at OS_DISK_AWAIT_CRITICAL_MS (50); the value is the worse of
' the two graded (the combined await when neither was).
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

' A uint32 reaches VBScript as a signed Long: past 2^31 it reads negative.
Function U32(x)
    U32 = CDbl(x)
    If U32 < 0 Then U32 = U32 + 4294967296
End Function

Function Grade(ms)
    If ms >= criticalMs Then
        Grade = "CRITICAL"
    ElseIf ms >= warnMs Then
        Grade = "WARNING"
    Else
        Grade = "OK"
    End If
End Function

Function Rank(s)
    Rank = 0
    If s = "WARNING" Then Rank = 1
    If s = "CRITICAL" Then Rank = 2
End Function

Function Shown(name)
    Shown = (name <> "_Total" And LCase(Left(name, 14)) <> "harddiskvolume")
End Function

Dim wmi, item, rows, sampleSeconds, warnMs, criticalMs, minIos, first, name, was
Dim freq, reads, writes, readSeconds, writeSeconds, ios, await, readMs, writeMs, iops, status, value, gradedOn, writeStatus
Const DISK_QUERY = "SELECT Name, AvgDisksecPerRead, AvgDisksecPerRead_Base, AvgDisksecPerWrite, AvgDisksecPerWrite_Base, Frequency_PerfTime, CurrentDiskQueueLength FROM Win32_PerfRawData_PerfDisk_LogicalDisk"
sampleSeconds = Setting("OS_SAMPLE_SECONDS", "2")
warnMs = Setting("OS_DISK_AWAIT_WARN_MS", "20")
criticalMs = Setting("OS_DISK_AWAIT_CRITICAL_MS", "50")
minIos = Setting("OS_DISK_MIN_IOS", "10")
rows = ""
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
Set first = CreateObject("Scripting.Dictionary")
For Each item In wmi.ExecQuery(DISK_QUERY)
    If Shown(item.Name) Then first(item.Name) = Array(U32(item.AvgDisksecPerRead), U32(item.AvgDisksecPerRead_Base), _
        U32(item.AvgDisksecPerWrite), U32(item.AvgDisksecPerWrite_Base))
Next
If Err.Number = 0 Then WScript.Sleep sampleSeconds * 1000
For Each item In wmi.ExecQuery(DISK_QUERY)
    If Err.Number <> 0 Then Exit For
    name = item.Name
    If Shown(name) And first.Exists(name) Then
        was = first(name)
        freq = CDbl(item.Frequency_PerfTime): If freq <= 0 Then freq = 1
        reads = U32(item.AvgDisksecPerRead_Base) - was(1)
        writes = U32(item.AvgDisksecPerWrite_Base) - was(3)
        readSeconds = (U32(item.AvgDisksecPerRead) - was(0)) / freq
        writeSeconds = (U32(item.AvgDisksecPerWrite) - was(2)) / freq
        ' A counter that went backwards wrapped (32-bit) or was reset: this disk is not measured this time.
        If reads >= 0 And writes >= 0 And readSeconds >= 0 And writeSeconds >= 0 Then
            ios = reads + writes
            await = 0: If ios > 0 Then await = (readSeconds + writeSeconds) * 1000 / ios
            readMs = 0: If reads > 0 Then readMs = readSeconds * 1000 / reads
            writeMs = 0: If writes > 0 Then writeMs = writeSeconds * 1000 / writes
            iops = ios / sampleSeconds
            status = "OK": value = await: gradedOn = "none (fewer than " & minIos & " reads and " & minIos & " writes)"
            If reads >= minIos Then
                status = Grade(readMs): value = readMs: gradedOn = "read"
            End If
            If writes >= minIos Then
                writeStatus = Grade(writeMs)
                If gradedOn <> "read" Or Rank(writeStatus) > Rank(status) Or (Rank(writeStatus) = Rank(status) And writeMs > value) Then
                    status = writeStatus: value = writeMs: gradedOn = "write"
                End If
            End If
            rows = AddRow(rows, Row(name, Num(value), "ms", status, "device=" & name & ", graded_on=" & gradedOn & _
                ", r_await_ms=" & Num(readMs) & ", w_await_ms=" & Num(writeMs) & ", await_ms=" & Num(await) & _
                ", reads_in_sample=" & reads & ", writes_in_sample=" & writes & ", iops=" & Num(iops) & _
                ", queue=" & CDbl(item.CurrentDiskQueueLength) & ", ios_in_sample=" & ios & ", warn_at_ms=" & warnMs & _
                ", critical_at_ms=" & criticalMs & ", reads_total=" & U32(item.AvgDisksecPerRead_Base) & _
                ", read_ms_total=" & Round(U32(item.AvgDisksecPerRead) * 1000 / freq, 0) & _
                ", writes_total=" & U32(item.AvgDisksecPerWrite_Base) & _
                ", write_ms_total=" & Round(U32(item.AvgDisksecPerWrite) * 1000 / freq, 0) & ", timer_bits=32 (the ms totals wrap)"))
        End If
    End If
Next
If Err.Number <> 0 Then
    If InStr(1, Err.Description, "Invalid class", vbTextCompare) > 0 Or Err.Number = &H80041010 Then
        rows = Row("disk_perf_counters", "NOT_REGISTERED", "status", "LOGGING", _
            "The PerfDisk counters could not be read (NOT_REGISTERED), so disk latency was not measured this time. " & _
            "A MONITORING gap on the host, not a disk fault. wmi_class=Win32_PerfRawData_PerfDisk_LogicalDisk, error=" & Err.Description)
    Else
        rows = Row("disks", "UNKNOWN", "ms", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description)
    End If
ElseIf rows = "" Then
    rows = Row("disks", "UNKNOWN", "ms", "UNKNOWN", "No volume was read twice.")
End If
WScript.Echo "[" & rows & "]"
