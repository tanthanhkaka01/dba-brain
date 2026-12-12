' OS_NETWORK for a Windows host reached over WMI (Windows Server 2003: no PowerShell, no Get-NetAdapter),
' run by cscript on the host. The same rows, items and thresholds as os/windows/011_os_network.ps1:
' one row per connection that is up (Win32_NetworkAdapter.NetConnectionStatus 2; item: its connection
' name, value: its IPv4 addresses) with send / receive Mbps rows, from
' Win32_PerfRawData_Tcpip_NetworkInterface read twice a second apart.
' - errors in the sample as % of the packets it moved, WARNING at OS_NET_ERROR_WARN_PERCENT (1) once
'   it moved OS_NET_MIN_PACKETS (100); the since-boot totals in the message, not graded;
' - a connection with media disconnected (status 7) while it holds a configured IPv4 address: WARNING;
'   with no address, or disabled: LOGGING.
' The link speed is the counter's CurrentBandwidth: Win32_NetworkAdapter.Speed is empty on 2003.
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

' A uint32 reaches VBScript as a signed Long: past 2^31 it reads negative. A uint64 comes as text.
Function U32(x)
    U32 = 0
    If IsNull(x) Or IsEmpty(x) Then Exit Function
    U32 = CDbl(x)
    If U32 < 0 Then U32 = U32 + 4294967296
End Function

' The growth of a counter between two reads; 2003's byte counters are 32-bit and wrap within hours.
Function Delta(a, b)
    Delta = b - a
    If Delta < 0 And a < 4294967296 Then Delta = Delta + 4294967296
    If Delta < 0 Then Delta = 0
End Function

' NetConnectionStatus, -1 when the adapter does not say.
Function LinkState(x)
    LinkState = -1
    If Not IsNull(x) And Not IsEmpty(x) Then LinkState = CLng(x)
End Function

' The perf instance of an adapter: its description with '#', '/', '\' as '_' and, on 2003, '(' ')' as '[' ']'.
Function PerfKey(stats, description)
    Dim k
    k = Replace(Replace(Replace(description & "", "#", "_"), "/", "_"), "\", "_")
    If stats.Exists(k) Then
        PerfKey = k
    Else
        PerfKey = Replace(Replace(k, "(", "["), ")", "]")
    End If
End Function

Const NET_QUERY = "SELECT Name, BytesSentPersec, BytesReceivedPersec, PacketsPersec, PacketsOutboundErrors, PacketsReceivedErrors, PacketsOutboundDiscarded, PacketsReceivedDiscarded, CurrentBandwidth, Timestamp_PerfTime, Frequency_PerfTime FROM Win32_PerfRawData_Tcpip_NetworkInterface"
Dim wmi, item, rows, errorWarn, minPackets, before, stats, ipByIndex, config, address, addresses, adapter
Dim name, key, stat, old, seconds, sent, received, errors, discards, sampleErrors, samplePackets, errorPercent, status
Dim speedMbps, packetsTotal, sendMbps, recvMbps, why, linkText
errorWarn = Setting("OS_NET_ERROR_WARN_PERCENT", "1")
minPackets = Setting("OS_NET_MIN_PACKETS", "100")
rows = ""
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
Set before = CreateObject("Scripting.Dictionary")
Set stats = CreateObject("Scripting.Dictionary")
For Each item In wmi.ExecQuery(NET_QUERY)
    before(item.Name & "") = Array(U32(item.BytesSentPersec), U32(item.BytesReceivedPersec), U32(item.PacketsPersec), _
        U32(item.PacketsOutboundErrors) + U32(item.PacketsReceivedErrors), U32(item.Timestamp_PerfTime))
Next
WScript.Sleep 1000
For Each item In wmi.ExecQuery(NET_QUERY)
    stats(item.Name & "") = Array(U32(item.BytesSentPersec), U32(item.BytesReceivedPersec), U32(item.PacketsPersec), _
        U32(item.PacketsOutboundErrors) + U32(item.PacketsReceivedErrors), U32(item.Timestamp_PerfTime), _
        U32(item.PacketsOutboundDiscarded) + U32(item.PacketsReceivedDiscarded), U32(item.CurrentBandwidth), U32(item.Frequency_PerfTime))
Next
' IPv4 addresses per adapter index (the configuration's Index is the adapter's DeviceID on 2003 too).
Set ipByIndex = CreateObject("Scripting.Dictionary")
For Each config In wmi.ExecQuery("SELECT Index, IPAddress FROM Win32_NetworkAdapterConfiguration WHERE IPEnabled = TRUE")
    addresses = ""
    If Not IsNull(config.IPAddress) Then
        For Each address In config.IPAddress
            If InStr(address, ":") = 0 And Left(address, 8) <> "169.254." And address <> "0.0.0.0" Then
                If addresses <> "" Then addresses = addresses & " "
                addresses = addresses & address
            End If
        Next
    End If
    If addresses <> "" Then ipByIndex(CStr(config.Index)) = addresses
Next
If Err.Number <> 0 Then
    WScript.Echo "[" & Row("network", "UNKNOWN", "text", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If

' A connection has a name (NetConnectionID); the adapters without one are miniports and the loopback.
For Each adapter In wmi.ExecQuery("SELECT Index, Name, NetConnectionID, NetConnectionStatus FROM Win32_NetworkAdapter WHERE NetConnectionID IS NOT NULL")
    name = adapter.NetConnectionID & ""
    addresses = ""
    If ipByIndex.Exists(CStr(adapter.Index)) Then addresses = ipByIndex(CStr(adapter.Index))
    If LinkState(adapter.NetConnectionStatus) = 2 Then
        If addresses = "" Then addresses = "unknown"
        key = PerfKey(stats, adapter.Name)
        sent = 0: received = 0: errors = 0: discards = 0: speedMbps = 0: packetsTotal = 0
        sampleErrors = 0: samplePackets = 0
        If stats.Exists(key) Then
            stat = stats(key)
            sent = stat(0): received = stat(1): errors = stat(3): discards = stat(5): packetsTotal = stat(2)
            speedMbps = Round(stat(6) / 1000000, 0)
        End If
        If stats.Exists(key) And before.Exists(key) Then
            old = before(key)
            sampleErrors = stat(3) - old(3): If sampleErrors < 0 Then sampleErrors = 0
            samplePackets = Delta(old(2), stat(2))
        End If
        errorPercent = 0
        If samplePackets > 0 Then errorPercent = Round(sampleErrors * 100 / samplePackets, 2)
        status = "OK"
        If samplePackets >= minPackets And errorPercent >= errorWarn Then status = "WARNING"
        rows = AddRow(rows, Row(name, addresses, "text", status, "link=Up, speed_mbps=" & speedMbps & ", bytes_sent=" & sent & _
            ", bytes_received=" & received & ", errors=" & errors & ", dropped=" & discards & ", errors_in_sample=" & sampleErrors & _
            ", packets_in_sample=" & samplePackets & ", error_percent=" & Num(errorPercent) & ", error_warn_percent=" & errorWarn & _
            ", errors_since_boot=" & errors & ", packets_total=" & packetsTotal))
        If stats.Exists(key) And before.Exists(key) Then
            ' The counters' own clock, not the script's sleep: a slow WMI answer stretches the second.
            seconds = 1
            If stat(7) > 0 And stat(4) > old(4) Then seconds = (stat(4) - old(4)) / stat(7)
            sendMbps = Round(Delta(old(0), stat(0)) / seconds * 8 / 1000000, 2)
            recvMbps = Round(Delta(old(1), stat(1)) / seconds * 8 / 1000000, 2)
            rows = AddRow(rows, Row(name & " send", Num(sendMbps), "Mbps", "OK", name & " is sending " & Num(sendMbps) & " Mbps (link speed " & speedMbps & " Mbps)."))
            rows = AddRow(rows, Row(name & " receive", Num(recvMbps), "Mbps", "OK", name & " is receiving " & Num(recvMbps) & " Mbps (link speed " & speedMbps & " Mbps)."))
        End If
    Else
        ' NetConnectionStatus: 7 media disconnected (Get-NetAdapter's Disconnected), 0 disabled, the rest as read.
        Select Case LinkState(adapter.NetConnectionStatus)
            Case 7
                linkText = "Disconnected"
                If addresses <> "" Then
                    status = "WARNING": why = "enabled and disconnected while it holds " & addresses & " - the path it serves is gone"
                Else
                    status = "LOGGING": why = "disconnected, no address configured on it: a spare port"
                End If
            Case 0
                linkText = "Disabled": status = "LOGGING": why = "Disabled (switched off or not present)"
            Case Else
                linkText = "NetConnectionStatus " & adapter.NetConnectionStatus
                status = "LOGGING": why = linkText & " (switched off or not present)"
        End Select
        rows = AddRow(rows, Row(name, addresses, "text", status, "link=" & linkText & ": " & why))
    End If
Next
If Err.Number <> 0 Then
    rows = Row("network", "UNKNOWN", "text", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description)
ElseIf rows = "" Then
    rows = Row("network", "UNKNOWN", "text", "UNKNOWN", "No network adapter is up.")
End If
WScript.Echo "[" & rows & "]"
