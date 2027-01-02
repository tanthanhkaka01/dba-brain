' SECURITY_HOST_LISTENERS for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by cscript on
' the host. The same rows, items and words as os/windows/032_security_host_listeners.ps1:
' - listen:<proto>:<port>     a port below the range Windows gives out by itself: any, address or loopback;
' - dynamic:<proto>:<program>:<scope> the ports inside that range, one row a program and scope, the numbers in the message. In 2003 it is
'   1025 to MaxUserPort (Tcpip\Parameters, 5000 where it is not set), so a database's own port (1521, 1433) and
'   Remote Desktop's (3389) lie inside it: their row is named by the program, the port is in the message;
' - owner:<proto>:<port>      the program again, for the comparison of two reads.
' let_in= is "not read": the firewall of 2003 keeps its rules another way. Always LOGGING: an inventory. netstat -ano says the ports and the process ids; its words are translated on a localized
' Windows, so a listening TCP socket is told by its remote end (0.0.0.0:0). Nothing is changed on the host.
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

Function Has(list, word)
    Has = (InStr(" " & list & " ", " " & word & " ") > 0)
End Function

Function Add(list, word)
    If word = "" Or Has(list, word) Then
        Add = list
    ElseIf list = "" Then
        Add = CStr(word)
    Else
        Add = list & " " & word
    End If
End Function

Function Widest(a, b)
    If a = "any" Or b = "any" Then
        Widest = "any"
    ElseIf a = "address" Or b = "address" Then
        Widest = "address"
    Else
        Widest = "loopback"
    End If
End Function

Dim wmi, shell, item, names, services, counts, low, high, reg, value
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
Set shell = CreateObject("WScript.Shell")
Set names = CreateObject("Scripting.Dictionary")
Set services = CreateObject("Scripting.Dictionary")
Set counts = CreateObject("Scripting.Dictionary")
For Each item In wmi.ExecQuery("SELECT Name, ProcessId FROM Win32_Process")
    names(CStr(item.ProcessId)) = Replace(item.Name, ".exe", "", 1, -1, 1)
Next
For Each item In wmi.ExecQuery("SELECT Name, ProcessId FROM Win32_Service WHERE State='Running'")
    services(CStr(item.ProcessId)) = Add(services(CStr(item.ProcessId)), item.Name)
    counts(CStr(item.ProcessId)) = counts(CStr(item.ProcessId)) + 1
Next
low = 1025
high = 5000
Set reg = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\default:StdRegProv")
value = Null
reg.GetDWORDValue &H80000002, "SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "MaxUserPort", value
If Not IsNull(value) And Not IsEmpty(value) Then high = CLng(value)
Err.Clear

Dim run, line, part, proto, at, address, port, pid, program, scope, inside, key, clients, order, i
Dim scopes, wheres, ports, programs, together
Set scopes = CreateObject("Scripting.Dictionary")
Set wheres = CreateObject("Scripting.Dictionary")
Set ports = CreateObject("Scripting.Dictionary")
Set programs = CreateObject("Scripting.Dictionary")
Set together = CreateObject("Scripting.Dictionary")
clients = 0
' By its full path: a process started over WMI may have no PATH to System32.
Set run = shell.Exec("""" & shell.ExpandEnvironmentStrings("%SystemRoot%") & "\system32\netstat.exe"" -ano")
Do While Not run.StdOut.AtEndOfStream
    line = Trim(Replace(run.StdOut.ReadLine, vbTab, " "))
    Do While InStr(line, "  ") > 0
        line = Replace(line, "  ", " ")
    Loop
    part = Split(line, " ")
    If UBound(part) >= 3 Then
        proto = LCase(part(0))
        If (proto = "tcp" And (part(2) = "0.0.0.0:0" Or part(2) = "[::]:0")) Or proto = "udp" Then
            at = InStrRev(part(1), ":")
            address = Replace(Replace(Left(part(1), at - 1), "[", ""), "]", "")
            port = CLng(Mid(part(1), at + 1))
            pid = part(UBound(part))
            program = ""
            If pid = "4" Then
                program = "System"
            ElseIf counts(pid) = 1 Then
                program = services(pid)
            ElseIf names.Exists(pid) Then
                program = Replace(names(pid), " ", "_")
            End If
            If address = "0.0.0.0" Or address = "::" Then
                scope = "any"
            ElseIf Left(address, 4) = "127." Or address = "::1" Then
                scope = "loopback"
            Else
                scope = "address"
            End If
            inside = (port >= low And port <= high)
            If inside And proto = "udp" Then
                clients = clients + 1
            Else
                If inside Then
                    key = "dynamic:" & proto & ":"
                    If program = "" Then key = key & "a process that has ended" Else key = key & program
                    key = key & ":" & scope
                Else
                    key = "listen:" & proto & ":" & port
                End If
                If scopes.Exists(key) Then scopes(key) = Widest(scopes(key), scope) Else scopes(key) = scope
                wheres(key) = Add(wheres(key), address)
                ports(key) = Add(ports(key), port)
                programs(key) = Add(programs(key), program)
                If counts(pid) > 1 Then
                    For Each item In Split(services(pid), " ")
                        together(key) = Add(together(key), item)
                    Next
                End If
            End If
        End If
    End If
Loop

Dim rows, owners, wide, said, bits
rows = ""
owners = ""
wide = 0
If scopes.Count = 0 Then
    rows = AddRow(rows, Row("listen", "unreadable", "unreadable", "LOGGING", "netstat -ano listed no listening port, which no Windows host is without: its output was not understood"))
Else
    For Each key In scopes.Keys
        bits = Split(key, ":")
        said = programs(key)
        If said = "" Then said = "not read"
        If scopes(key) = "any" Then wide = wide + 1
        line = "protocol=" & bits(1) & ", port=" & ports(key) & ", scope=" & scopes(key) & ", let_in=not read, program=" & said & ", addresses=" & wheres(key)
        If together(key) <> "" Then line = line & ", services=" & together(key)
        rows = AddRow(rows, Row(key, scopes(key), "listener", "LOGGING", line))
        If bits(0) = "listen" And programs(key) <> "" Then
            owners = AddRow(owners, Row("owner:" & bits(1) & ":" & bits(2), said, "owner", "LOGGING", "the program that holds " & bits(1) & ":" & bits(2)))
        End If
    Next
    If owners <> "" Then rows = AddRow(rows, owners)
    rows = AddRow(rows, Row("sections", "listen|dynamic@2|owner", "summary", "LOGGING", "what this read is made of; @2: one row a program and scope, not a program"))
    rows = AddRow(rows, Row("listeners", scopes.Count, "summary", "LOGGING", "on_every_address=" & wide & ", dynamic_range=" & low & "-" & high & _
        ", udp_client_sockets_not_listed=" & clients & ", read_by=netstat"))
End If
WScript.Echo "[" & rows & "]"
