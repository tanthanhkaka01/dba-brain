' OS_REBOOT_PENDING for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same row and the same three registry checks as
' os/windows/006_os_reboot_pending.ps1.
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

Const HKLM = &H80000002
Dim reg, names, types, rc, pending, values, value, text
Set reg = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\default:StdRegProv")
If Err.Number <> 0 Then
    WScript.Echo "[" & Row("reboot_pending", "UNKNOWN", "boolean", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If
pending = False
' A key that exists answers EnumValues with 0; a missing one with 2 (not found).
If reg.EnumValues(HKLM, "SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending", names, types) = 0 Then pending = True
If reg.EnumValues(HKLM, "SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired", names, types) = 0 Then pending = True
rc = reg.GetMultiStringValue(HKLM, "SYSTEM\CurrentControlSet\Control\Session Manager", "PendingFileRenameOperations", values)
If rc = 0 And IsArray(values) Then
    For Each value In values
        If Trim(value) <> "" Then pending = True
    Next
End If
If pending Then
    text = "True"
Else
    text = "False"
End If
If pending Then
    WScript.Echo "[" & Row("reboot_pending", text, "boolean", "WARNING", "Reboot pending is " & text & ".") & "]"
Else
    WScript.Echo "[" & Row("reboot_pending", text, "boolean", "OK", "Reboot pending is " & text & ".") & "]"
End If
