' OS_UPTIME for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same row as os/windows/007_os_uptime.ps1.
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

' A CIM datetime (20261119095845.375000+420: local time, then the offset from UTC in minutes) as
' UTC, in the form the PowerShell script prints.
Function CimToUtcText(text)
    Dim local, offset, utc
    local = DateSerial(CInt(Mid(text, 1, 4)), CInt(Mid(text, 5, 2)), CInt(Mid(text, 7, 2))) + _
            TimeSerial(CInt(Mid(text, 9, 2)), CInt(Mid(text, 11, 2)), CInt(Mid(text, 13, 2)))
    offset = CInt(Mid(text, 22, 4))
    utc = DateAdd("n", -offset, local)
    CimToUtcText = Year(utc) & "-" & Right("0" & Month(utc), 2) & "-" & Right("0" & Day(utc), 2) & "T" & _
        Right("0" & Hour(utc), 2) & ":" & Right("0" & Minute(utc), 2) & ":" & Right("0" & Second(utc), 2) & "Z"
End Function

Function CimToLocal(text)
    CimToLocal = DateSerial(CInt(Mid(text, 1, 4)), CInt(Mid(text, 5, 2)), CInt(Mid(text, 7, 2))) + _
                 TimeSerial(CInt(Mid(text, 9, 2)), CInt(Mid(text, 11, 2)), CInt(Mid(text, 13, 2)))
End Function

Dim wmi, item, boot, now, uptime
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
For Each item In wmi.ExecQuery("SELECT LastBootUpTime, LocalDateTime FROM Win32_OperatingSystem")
    boot = item.LastBootUpTime: now = item.LocalDateTime
Next
If Err.Number <> 0 Or IsEmpty(boot) Then
    WScript.Echo "[" & Row("uptime", "UNKNOWN", "seconds", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If
' Both read from WMI in the same local time, so their difference needs no offset.
uptime = DateDiff("s", CimToLocal(boot), CimToLocal(now))
WScript.Echo "[" & Row("uptime", CStr(uptime), "seconds", "OK", "System uptime is " & uptime & _
    " seconds. last_boot_time=" & CimToUtcText(boot)) & "]"
