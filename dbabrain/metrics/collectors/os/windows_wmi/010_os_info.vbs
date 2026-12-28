' OS_INFO for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by cscript on
' the host. The same rows as os/windows/010_os_info.ps1.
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

Function CimToLocal(text)
    CimToLocal = DateSerial(CInt(Mid(text, 1, 4)), CInt(Mid(text, 5, 2)), CInt(Mid(text, 7, 2))) + _
                 TimeSerial(CInt(Mid(text, 9, 2)), CInt(Mid(text, 11, 2)), CInt(Mid(text, 13, 2)))
End Function

Function CimToUtcText(text)
    Dim utc
    utc = DateAdd("n", -CInt(Mid(text, 22, 4)), CimToLocal(text))
    CimToUtcText = Year(utc) & "-" & Right("0" & Month(utc), 2) & "-" & Right("0" & Day(utc), 2) & "T" & _
        Right("0" & Hour(utc), 2) & ":" & Right("0" & Minute(utc), 2) & ":" & Right("0" & Second(utc), 2) & "Z"
End Function

Dim wmi, item, os, cs, tz, uptime, architecture, rows
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
For Each item In wmi.ExecQuery("SELECT Caption, Version, BuildNumber, LastBootUpTime, LocalDateTime FROM Win32_OperatingSystem")
    Set os = item
Next
For Each item In wmi.ExecQuery("SELECT DNSHostName, Name, Domain, Manufacturer, Model, SystemType FROM Win32_ComputerSystem")
    Set cs = item
Next
If Err.Number <> 0 Or IsEmpty(os) Or IsEmpty(cs) Then
    WScript.Echo "[" & Row("os_info", "UNKNOWN", "text", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If
' 2003 has no Win32_OperatingSystem.OSArchitecture (it arrived with Vista); SystemType says the same
' ("X86-based PC", "x64-based PC").
architecture = cs.SystemType
For Each item In wmi.ExecQuery("SELECT StandardName FROM Win32_TimeZone")
    tz = item.StandardName
Next
Err.Clear
uptime = DateDiff("s", CimToLocal(os.LastBootUpTime), CimToLocal(os.LocalDateTime))
rows = Row("os_name", os.Caption, "text", "OK", "os_family=Windows, edition=" & os.Caption & ", version=" & os.Version & _
    ", build=" & os.BuildNumber & ", architecture=" & architecture)
' DNSHostName is not on 2003's Win32_ComputerSystem; Name is the same host name there.
Dim hostName
hostName = cs.DNSHostName
If Err.Number <> 0 Or IsNull(hostName) Or IsEmpty(hostName) Then hostName = cs.Name
Err.Clear
rows = rows & "," & Row("hostname", hostName, "text", "OK", "domain=" & cs.Domain & ", manufacturer=" & cs.Manufacturer & ", model=" & cs.Model)
rows = rows & "," & Row("timezone", tz, "text", "OK", "timezone=" & tz)
rows = rows & "," & Row("last_boot_time", CimToUtcText(os.LastBootUpTime), "timestamp", "OK", "uptime_seconds=" & uptime)

' What it runs on, by what its firmware calls itself, as the two other scripts read it.
Dim maker, model, firmware, hypervisor, machine, facts, registry, vmName, vmHost
maker = Trim(Replace(Replace(cs.Manufacturer & "", ",", " "), "  ", " "))
model = Trim(Replace(cs.Model & "", ",", " "))
firmware = LCase(maker & " " & model)
hypervisor = ""
If InStr(firmware, "microsoft") > 0 And InStr(firmware, "virtual machine") > 0 Then
    hypervisor = "Hyper-V"
ElseIf InStr(firmware, "vmware") > 0 Then
    hypervisor = "VMware"
ElseIf InStr(firmware, "virtualbox") > 0 Or InStr(firmware, "innotek") > 0 Then
    hypervisor = "VirtualBox"
ElseIf InStr(firmware, "qemu") > 0 Or InStr(firmware, "kvm") > 0 Or InStr(firmware, "standard pc") > 0 Then
    hypervisor = "KVM"
ElseIf InStr(firmware, "xen") > 0 Or InStr(firmware, "hvm domu") > 0 Then
    hypervisor = "Xen"
End If
machine = "physical"
If hypervisor <> "" Then machine = "virtual"
If firmware = " " Then machine = "unknown"
facts = "kind=" & machine
If hypervisor <> "" Then facts = facts & ", hypervisor=" & hypervisor
facts = facts & ", manufacturer=" & maker & ", model=" & model
If hypervisor = "Hyper-V" Then
    Const HKLM = &H80000002
    Set registry = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\default:StdRegProv")
    registry.GetStringValue HKLM, "SOFTWARE\Microsoft\Virtual Machine\Guest\Parameters", "VirtualMachineName", vmName
    registry.GetStringValue HKLM, "SOFTWARE\Microsoft\Virtual Machine\Guest\Parameters", "PhysicalHostName", vmHost
    If vmName & "" <> "" Then
        facts = facts & ", vm_name=" & Replace(vmName, ",", " ") & ", vm_host=" & Replace(vmHost & "", ",", " ")
    Else
        facts = facts & ", names=Hyper-V's data exchange service does not run in this machine"
    End If
ElseIf hypervisor <> "" Then
    facts = facts & ", names=" & hypervisor & " does not tell a machine its own name or its host"
End If
Err.Clear
rows = rows & "," & Row("machine", machine, "text", "OK", facts)
WScript.Echo "[" & rows & "]"
