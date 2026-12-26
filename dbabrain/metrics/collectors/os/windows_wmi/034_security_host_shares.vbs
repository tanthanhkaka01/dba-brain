' SECURITY_HOST_SHARES for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by cscript on the host.
' The same items, values and words as os/windows/034_security_host_shares.ps1: what a group everybody is in may do is what the
' share AND the root of its folder both let it. The groups by SID: Everyone, Anonymous, Users, Guests, Authenticated Users, Domain
' Users, Domain Guests. Always LOGGING: an inventory. Nothing is changed on the host.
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

Function AddRow(rows, r)
    If rows = "" Then
        AddRow = r
    Else
        AddRow = rows & "," & r
    End If
End Function

Function Broad(sid)
    Broad = (sid = "S-1-1-0" Or sid = "S-1-5-7" Or sid = "S-1-5-11" Or sid = "S-1-5-32-545" Or sid = "S-1-5-32-546" Or _
             (Left(sid, 9) = "S-1-5-21-" And (Right(sid, 4) = "-513" Or Right(sid, 4) = "-514")))
End Function

' 2: write data, append, generic write or all; 1: read data, generic read; 0: neither. A mask over 2^31 is told by its size.
Function Reach(mask)
    Dim m, low
    m = CDbl(mask)
    If m < 0 Then m = m + 4294967296
    Reach = 0
    If m >= 2147483648 Then
        Reach = 1
        m = m - 2147483648
    End If
    low = CLng(m)
    If (low And &H50000006) <> 0 Then
        Reach = 2
    ElseIf (low And 1) <> 0 Then
        Reach = 1
    End If
End Function

Function Said(level)
    Said = Split("nothing read write", " ")(level)
End Function

Function Join2(list, word)
    If list = "" Then
        Join2 = word
    ElseIf InStr("; " & list & ";", "; " & word & ";") > 0 Then
        Join2 = list
    Else
        Join2 = list & "; " & word
    End If
End Function

' The widest a broad group may do in one list, and its entries in words (all of them, or the broad ones alone).
Dim told
Function Widest(descriptor, onlyBroad)
    Dim ace, level, who
    Widest = 0
    told = ""
    For Each ace In descriptor.DACL
        If ace.AceType = 0 Then
            level = Reach(ace.AccessMask)
            who = ace.Trustee.Name
            If ace.Trustee.Domain <> "" Then who = ace.Trustee.Domain & "\" & who
            If Broad(ace.Trustee.SIDString) Then
                If level > Widest Then Widest = level
                told = Join2(told, who & " " & Said(level))
            ElseIf Not onlyBroad Then
                told = Join2(told, who & " " & Said(level))
            End If
        End If
    Next
End Function

Dim wmi, share, rows, count, own, open_, setting, descriptor, code, a, b, throughShare, inFolder, unread, value, line
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate,(Security)}!\\.\root\cimv2")
rows = ""
count = 0
own = 0
open_ = 0
For Each share In wmi.ExecQuery("SELECT Name, Path, Type FROM Win32_Share")
    If share.Type <> 0 Then
        own = own + 1
    Else
        count = count + 1
        a = 0
        b = 0
        unread = ""
        throughShare = ""
        inFolder = ""
        Err.Clear
        Set setting = wmi.Get("Win32_LogicalShareSecuritySetting.Name='" & share.Name & "'")
        If Err.Number = 0 Then code = setting.GetSecurityDescriptor(descriptor)
        If Err.Number <> 0 Or code <> 0 Then
            unread = Join2(unread, "the share")
        Else
            a = Widest(descriptor, False)
            throughShare = told
        End If
        Err.Clear
        Set setting = wmi.Get("Win32_LogicalFileSecuritySetting.Path='" & Replace(share.Path, "\", "\\") & "'")
        If Err.Number = 0 Then code = setting.GetSecurityDescriptor(descriptor)
        If Err.Number <> 0 Or code <> 0 Then
            unread = Join2(unread, "the folder")
        Else
            b = Widest(descriptor, True)
            inFolder = told
        End If
        Err.Clear
        If b < a Then a = b
        If unread <> "" Then
            value = "not read"
        ElseIf a = 2 Then
            value = "anyone writes"
            open_ = open_ + 1
        ElseIf a = 1 Then
            value = "anyone reads"
        Else
            value = "named accounts only"
        End If
        line = "kind=Windows share | share=" & share.Name & " | path=" & share.Path & " | through_the_share=" & throughShare & " | anyone_in_the_folder=" & inFolder
        If unread <> "" Then line = line & " | not_read=" & unread
        rows = AddRow(rows, Row("share:" & share.Name, value, "share", "LOGGING", line))
    End If
Next
rows = AddRow(rows, Row("shares", count, "summary", "LOGGING", "anyone_writes=" & open_ & " | windows_own_not_listed=" & own))
WScript.Echo "[" & rows & "]"
