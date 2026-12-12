' OS_DISK_USAGE for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows, items and thresholds as os/windows/003_os_disk_usage.ps1.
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

Dim wmi, item, rows, size, free, usedPercent, status, gb
gb = 1073741824
rows = ""
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
' Fixed disks (DriveType 3), as the PowerShell script's DriveInfo Fixed; uint64 arrives as text.
For Each item In wmi.ExecQuery("SELECT DeviceID, Size, FreeSpace, FileSystem, VolumeName FROM Win32_LogicalDisk WHERE DriveType=3")
    If Not IsNull(item.Size) Then
        size = CDbl(item.Size): free = CDbl(item.FreeSpace)
        If size > 0 Then
            usedPercent = (size - free) / size * 100
            If usedPercent >= 95 Then
                status = "CRITICAL"
            ElseIf usedPercent >= 85 Then
                status = "WARNING"
            Else
                status = "OK"
            End If
            If rows <> "" Then rows = rows & ","
            rows = rows & Row(item.DeviceID, Num(usedPercent), "percent", status, item.DeviceID & " usage is " & _
                Num(usedPercent) & " percent. total_gb=" & Num(size / gb) & ", used_gb=" & Num((size - free) / gb) & _
                ", free_gb=" & Num(free / gb) & ", free_percent=" & Num(free / size * 100) & ", filesystem=" & _
                item.FileSystem & ", label=" & item.VolumeName)
        End If
    End If
Next
If Err.Number <> 0 Then
    WScript.Echo "[" & Row("disk_usage", "UNKNOWN", "percent", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If
If rows = "" Then rows = Row("disk_usage", "UNKNOWN", "percent", "UNKNOWN", "No fixed disks were found.")

' How busy the storage is, from the raw counters differenced over one second - the PowerShell
' script's way, and the same per-disk queue threshold (2 and 4 outstanding requests per disk).
Dim before, after, readA, writeA, tsA, freq, readB, writeB, tsB, seconds, queue, diskCount
Dim breakdown, warnAt, criticalAt, queueStatus, readKbps, writeKbps
Err.Clear
For Each item In wmi.ExecQuery("SELECT Name, DiskReadBytesPersec, DiskWriteBytesPersec, Timestamp_PerfTime, Frequency_PerfTime FROM Win32_PerfRawData_PerfDisk_PhysicalDisk WHERE Name='_Total'")
    readA = CDbl(item.DiskReadBytesPersec): writeA = CDbl(item.DiskWriteBytesPersec)
    tsA = CDbl(item.Timestamp_PerfTime): freq = CDbl(item.Frequency_PerfTime)
Next
WScript.Sleep 1000
diskCount = 0: breakdown = ""
For Each item In wmi.ExecQuery("SELECT Name, DiskReadBytesPersec, DiskWriteBytesPersec, CurrentDiskQueueLength, Timestamp_PerfTime FROM Win32_PerfRawData_PerfDisk_PhysicalDisk")
    If item.Name = "_Total" Then
        readB = CDbl(item.DiskReadBytesPersec): writeB = CDbl(item.DiskWriteBytesPersec)
        tsB = CDbl(item.Timestamp_PerfTime): queue = CDbl(item.CurrentDiskQueueLength)
    Else
        diskCount = diskCount + 1
        If breakdown <> "" Then breakdown = breakdown & "; "
        breakdown = breakdown & item.Name & "=" & CDbl(item.CurrentDiskQueueLength)
    End If
Next
If Err.Number <> 0 Or IsEmpty(tsB) Or IsEmpty(freq) Then
    If Err.Number = 0 Then Err.Raise 1, , "PhysicalDisk _Total instance not found."
    If InStr(1, Err.Description, "Invalid class", vbTextCompare) > 0 Or Err.Number = &H80041010 Then
        rows = rows & "," & Row("disk_perf_counters", "NOT_REGISTERED", "status", "LOGGING", _
            "The PerfDisk performance-counter class is not registered on this host, so disk throughput and queue " & _
            "length cannot be read (volume free space above is unaffected). This is a MONITORING gap on the host, " & _
            "not a disk fault. wmi_class=Win32_PerfRawData_PerfDisk_PhysicalDisk, error=" & Err.Description)
    Else
        rows = rows & "," & Row("disk_queue_length", "UNKNOWN", "requests", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description)
    End If
Else
    seconds = (tsB - tsA) / freq
    If seconds < 0.001 Then seconds = 0.001
    readKbps = (readB - readA) / seconds / 1024
    writeKbps = (writeB - writeA) / seconds / 1024
    If readKbps < 0 Then readKbps = 0
    If writeKbps < 0 Then writeKbps = 0
    rows = rows & "," & Row("disk_read_kbps", Num(readKbps), "KB/s", "OK", "Disk read throughput is " & Num(readKbps) & " KB/s (all physical disks).")
    rows = rows & "," & Row("disk_write_kbps", Num(writeKbps), "KB/s", "OK", "Disk write throughput is " & Num(writeKbps) & " KB/s (all physical disks).")
    If diskCount < 1 Then diskCount = 1
    If breakdown = "" Then breakdown = "unavailable"
    warnAt = 2 * diskCount: criticalAt = 4 * diskCount
    ' Reported, not graded (2.1.0): one instantaneous queue sample is no finding - latency is.
    If queue >= warnAt Then
        queueStatus = "LOGGING"
    Else
        queueStatus = "OK"
    End If
    rows = rows & "," & Row("disk_queue_length", Num(queue), "requests", queueStatus, _
        "Total outstanding IO requests across all " & diskCount & " physical disk(s) is " & Num(queue) & _
        " (avg " & Num(queue / diskCount) & " per disk); one instantaneous sample, not an average over time. " & _
        "Per disk: " & breakdown & ". physical_disks=" & diskCount & ", avg_per_disk=" & Num(queue / diskCount) & _
        ", warn_at=" & warnAt & ", critical_at=" & criticalAt & ", graded=no (OS_DISK_LATENCY grades)")
End If
WScript.Echo "[" & rows & "]"
