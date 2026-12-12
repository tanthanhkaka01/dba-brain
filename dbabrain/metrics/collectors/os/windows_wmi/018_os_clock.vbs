' OS_CLOCK (2.1.0, 1.505) for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run
' by cscript on the host. The same row as os/windows/018_os_clock.ps1: server_utc, utc_offset_minutes,
' time_zone - the host's clock as the operating system reads it, beside the database's own reading.
Option Explicit
On Error Resume Next

Function Two(n)
    Two = Right("0" & CStr(n), 2)
End Function

Dim wmi, item, text, offset, localTime, utc, fraction, zoneName
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
For Each item In wmi.ExecQuery("SELECT LocalDateTime FROM Win32_OperatingSystem")
    text = item.LocalDateTime
Next
For Each item In wmi.ExecQuery("SELECT StandardName FROM Win32_TimeZone")
    zoneName = item.StandardName
Next
If Err.Number <> 0 Or IsEmpty(text) Then
    ' Not the clock contract: the metrics app reads a row without server_utc as "could not be read".
    WScript.Echo "[{""server_utc"":"""",""utc_offset_minutes"":null,""time_zone"":""error " & Err.Number & """}]"
    WScript.Quit 0
End If
' A CIM datetime: 20261209121314.375000+420 - local time, microseconds, then minutes from UTC.
localTime = DateSerial(CInt(Mid(text, 1, 4)), CInt(Mid(text, 5, 2)), CInt(Mid(text, 7, 2))) + _
            TimeSerial(CInt(Mid(text, 9, 2)), CInt(Mid(text, 11, 2)), CInt(Mid(text, 13, 2)))
fraction = Mid(text, 16, 6)
offset = CInt(Mid(text, 22, 4))
utc = DateAdd("n", -offset, localTime)
zoneName = Replace(Replace(CStr(zoneName), """", ""), "\", "")
WScript.Echo "[{""server_utc"":""" & Year(utc) & "-" & Two(Month(utc)) & "-" & Two(Day(utc)) & " " & _
    Two(Hour(utc)) & ":" & Two(Minute(utc)) & ":" & Two(Second(utc)) & "." & fraction & _
    """,""utc_offset_minutes"":" & offset & ",""time_zone"":""" & zoneName & """}]"
