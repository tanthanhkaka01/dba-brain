' OS_FILESYSTEM_HEALTH for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows, items and thresholds as os/windows/025_os_filesystem_health.ps1:
' one row per local volume with a filesystem (Win32_Volume, DriveType 3 - Windows Server 2003 is its
' first server), value dirty / clean, the NTFS dirty bit WARNING. Item: the drive letter, else the
' label, else the device id.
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

Dim wmi, item, rows, name, dirty, value, status, why, capacity, free
rows = ""
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
For Each item In wmi.ExecQuery("SELECT DeviceID, DriveLetter, Label, FileSystem, Capacity, FreeSpace, DirtyBitSet FROM Win32_Volume WHERE DriveType = 3")
    If Err.Number <> 0 Then Exit For
    If Not IsNull(item.FileSystem) And item.FileSystem & "" <> "" Then
        name = item.DriveLetter & ""
        If name = "" Then name = item.Label & ""
        If name = "" Then name = item.DeviceID & ""
        dirty = False
        If Not IsNull(item.DirtyBitSet) Then dirty = CBool(item.DirtyBitSet)
        If dirty Then
            value = "dirty": status = "WARNING"
            why = "NTFS met corruption it could not mend online: chkdsk runs at the next boot - read the System log (Ntfs; disk; 55 / 98 / 153) and plan the check"
        Else
            value = "clean": status = "OK": why = "clean"
        End If
        capacity = 0: free = 0
        If Not IsNull(item.Capacity) Then capacity = CDbl(item.Capacity)
        If Not IsNull(item.FreeSpace) Then free = CDbl(item.FreeSpace)
        rows = AddRow(rows, Row(name, value, "state", status, "volume=" & name & ", label=" & Replace(item.Label & "", ",", ";") & _
            ", filesystem=" & item.FileSystem & ", capacity_gb=" & Replace(CStr(Round(capacity / 1073741824, 1)), ",", ".") & _
            ", free_gb=" & Replace(CStr(Round(free / 1073741824, 1)), ",", ".") & ", dirty=" & dirty & ": " & why))
    End If
Next
If Err.Number <> 0 Then
    If InStr(1, Err.Description, "Invalid", vbTextCompare) > 0 Or Err.Number = &H80041010 Or Err.Number = &H80041017 Then
        rows = Row("volumes", "n/a", "state", "LOGGING", "not read: Win32_Volume (or its DirtyBitSet) is not answered on this host. Error " & _
            Err.Number & ": " & Err.Description)
    Else
        rows = Row("volumes", "UNKNOWN", "state", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description)
    End If
ElseIf rows = "" Then
    rows = Row("volumes", "none", "state", "OK", "No local volume with a filesystem was found.")
End If
WScript.Echo "[" & rows & "]"
