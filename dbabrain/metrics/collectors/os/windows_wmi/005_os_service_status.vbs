' OS_SERVICE_STATUS for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows as os/windows/005_os_service_status.ps1: OS_SERVICE_NAMES is a
' comma-separated list of service names, display names or * patterns; each match is its own row.
' Since 2.1.0 the auto_services row too: every service set to start automatically that is not
' running, WARNING once the host has been up OS_SERVICE_BOOT_GRACE_SECONDS (600), names in
' OS_AUTO_SERVICES_IGNORE (Zabbix's defaults) left out. Windows Server 2003 has no delayed or
' trigger start, so nothing else is left out here.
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

' A PowerShell -like match: * and ? wildcards, no case.
Function Matches(text, pattern)
    Dim re
    Set re = New RegExp
    re.IgnoreCase = True
    re.Pattern = "^" & Replace(Replace(Replace(Replace(Replace(Replace(Replace(Replace(pattern, "\", "\\"), ".", "\."), _
        "$", "\$"), "(", "\("), ")", "\)"), "+", "\+"), "*", ".*"), "?", ".") & "$"
    Matches = re.Test(text)
End Function

' A numeric setting from the environment, else its default.
Function Setting(name, default)
    Dim value
    value = CreateObject("WScript.Shell").Environment("PROCESS")(name)
    If value <> "" Then
        Setting = CDbl(value)
    Else
        Setting = CDbl(default)
    End If
End Function

' A CIM datetime's local time (20261119095845.375000+420).
Function CimLocal(text)
    CimLocal = DateSerial(CInt(Mid(text, 1, 4)), CInt(Mid(text, 5, 2)), CInt(Mid(text, 7, 2))) + _
               TimeSerial(CInt(Mid(text, 9, 2)), CInt(Mid(text, 11, 2)), CInt(Mid(text, 13, 2)))
End Function

' A PowerShell service Status, from WMI's State ("Running" -> Running, "Stopped" -> Stopped, ...).
Function StatusName(state)
    StatusName = Replace(state, " ", "")
End Function

Dim wmi, shell, names, name, rows, services, svc, found, item, status, i
Set shell = CreateObject("WScript.Shell")
names = Split(shell.Environment("PROCESS")("OS_SERVICE_NAMES"), ",")
' The PowerShell script's default is WinRM and W32Time; a host reached over WMI has no WinRM.
If UBound(names) < 0 Then names = Array("W32Time")
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
Set services = wmi.ExecQuery("SELECT Name, DisplayName, State FROM Win32_Service")
If Err.Number <> 0 Then
    WScript.Echo "[" & Row("service_status", "UNKNOWN", "status", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
    WScript.Quit 0
End If
rows = ""
For i = 0 To UBound(names)
    name = Trim(names(i))
    If name <> "" Then
        ' By service name first, then by display name, as Get-Service -Name / -DisplayName.
        found = 0
        For Each svc In services
            If Matches(svc.Name, name) Then
                found = found + 1
            End If
        Next
        For Each svc In services
            If (found > 0 And Matches(svc.Name, name)) Or (found = 0 And Matches(svc.DisplayName, name)) Then
                If found = 0 Then found = -1
                status = "CRITICAL"
                If svc.State = "Running" Then status = "OK"
                item = svc.DisplayName
                If item = "" Then item = svc.Name
                If rows <> "" Then rows = rows & ","
                rows = rows & Row(item, StatusName(svc.State), "status", status, "Service " & item & " status is " & _
                    StatusName(svc.State) & ". service_name=" & svc.Name & ", configured_as=" & name)
            End If
        Next
        If found = 0 Then
            If rows <> "" Then rows = rows & ","
            rows = rows & Row(name, "NOT_FOUND", "status", "WARNING", "Service " & name & " was not found.")
        End If
    End If
Next

' Automatic services that are not running.
Dim env, grace, ignoreList, boot, now, uptime, stopped, listed, counted, ignored, skip, k, autoStatus
Set env = shell.Environment("PROCESS")
grace = Setting("OS_SERVICE_BOOT_GRACE_SECONDS", "600")
ignoreList = Split("RemoteRegistry,MMCSS,gupdate,SysmonLog,clr_optimization_v2.0.50727_32,clr_optimization_v4.0.30319_32", ",")
If env("OS_AUTO_SERVICES_IGNORE") <> "" Then ignoreList = Split(env("OS_AUTO_SERVICES_IGNORE"), ",")
Err.Clear
For Each item In wmi.ExecQuery("SELECT LastBootUpTime, LocalDateTime FROM Win32_OperatingSystem")
    boot = item.LastBootUpTime: now = item.LocalDateTime
Next
Set stopped = wmi.ExecQuery("SELECT Name, DisplayName, State FROM Win32_Service WHERE StartMode='Auto' AND State<>'Running'")
counted = 0: ignored = 0: listed = ""
For Each svc In stopped
    skip = False
    For k = 0 To UBound(ignoreList)
        If Trim(ignoreList(k)) <> "" Then
            If Matches(svc.Name, Trim(ignoreList(k))) Or Matches(svc.DisplayName, Trim(ignoreList(k))) Then skip = True
        End If
    Next
    If skip Then
        ignored = ignored + 1
    Else
        counted = counted + 1
        If listed <> "" Then listed = listed & "; "
        listed = listed & svc.DisplayName & " (" & svc.Name & ") " & StatusName(svc.State)
    End If
Next
If rows <> "" Then rows = rows & ","
If Err.Number <> 0 Or IsEmpty(boot) Then
    rows = rows & Row("auto_services", "n/a", "services", "LOGGING", "not read: the automatic services could not be listed. Error " & Err.Number & ": " & Err.Description)
Else
    uptime = DateDiff("s", CimLocal(boot), CimLocal(now))
    If counted = 0 Then
        rows = rows & Row("auto_services", "0", "services", "OK", "Every automatic service is running. ignored=" & ignored)
    Else
        autoStatus = "WARNING"
        If uptime < grace Then autoStatus = "LOGGING"
        rows = rows & Row("auto_services", CStr(counted), "services", autoStatus, counted & _
            " automatic service(s) not running: " & listed & ". uptime_seconds=" & uptime & ", grace_seconds=" & grace & ", ignored=" & ignored)
    End If
End If
WScript.Echo "[" & rows & "]"
