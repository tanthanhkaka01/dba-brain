' OS_MEMORY_USAGE for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows, items and thresholds as os/windows/002_os_memory_usage.ps1.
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

Dim wmi, os, item, rows, totalGb, availableGb, usedGb, usedPercent, status
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
For Each item In wmi.ExecQuery("SELECT TotalVisibleMemorySize, FreePhysicalMemory FROM Win32_OperatingSystem")
    Set os = item
Next
If Err.Number <> 0 Or IsEmpty(os) Then
    WScript.Echo "[" & Row("memory_usage", "UNKNOWN", "percent", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If

' Physical memory (what an operator reads as "RAM used"), not committed bytes. KiB -> GiB.
totalGb = CDbl(os.TotalVisibleMemorySize) / 1048576
availableGb = CDbl(os.FreePhysicalMemory) / 1048576
usedGb = totalGb - availableGb
usedPercent = 0
If totalGb > 0 Then usedPercent = usedGb / totalGb * 100
If usedPercent >= 95 Then
    status = "CRITICAL"
ElseIf usedPercent >= 85 Then
    status = "WARNING"
Else
    status = "OK"
End If
rows = Row("memory_usage", Num(usedPercent), "percent", status, "Memory usage is " & Num(usedPercent) & _
    " percent. total_gb=" & Num(totalGb) & ", used_gb=" & Num(usedGb) & ", available_gb=" & Num(availableGb))
rows = rows & "," & Row("memory_used_mb", CStr(Round(usedGb * 1024, 0)), "MB", "OK", "Memory used is " & _
    Round(usedGb * 1024, 0) & " MB of " & Round(totalGb * 1024, 0) & " MB.")

' Pagefile is the Windows equivalent of swap; its sizes are in MB.
Dim pageTotal, pageUsed, pageCount, pagePercent, pageStatus
pageTotal = 0: pageUsed = 0: pageCount = 0
Err.Clear
For Each item In wmi.ExecQuery("SELECT AllocatedBaseSize, CurrentUsage FROM Win32_PageFileUsage")
    pageCount = pageCount + 1
    pageTotal = pageTotal + CDbl(item.AllocatedBaseSize)
    pageUsed = pageUsed + CDbl(item.CurrentUsage)
Next
If Err.Number <> 0 Then
    rows = rows & "," & Row("pagefile_usage", "UNKNOWN", "percent", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description)
ElseIf pageCount = 0 Then
    rows = rows & "," & Row("pagefile_usage", "0", "percent", "OK", "swap_total_gb=0, swap_used_gb=0; no pagefile is configured.")
Else
    pagePercent = 0
    If pageTotal > 0 Then pagePercent = pageUsed / pageTotal * 100
    pageStatus = "OK"
    If pagePercent >= 90 Then pageStatus = "WARNING"
    rows = rows & "," & Row("pagefile_usage", Num(pagePercent), "percent", pageStatus, "Pagefile usage is " & _
        Num(pagePercent) & " percent. swap_total_gb=" & Num(pageTotal / 1024) & ", swap_used_gb=" & Num(pageUsed / 1024))
End If
WScript.Echo "[" & rows & "]"
