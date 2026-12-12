' OS_CPU_USAGE for a Windows host reached over WMI (Windows Server 2003: no PowerShell), run by
' cscript on the host. The same rows, items and thresholds as os/windows/001_os_cpu_usage.ps1.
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

Function Fail(item, unit)
    Fail = "[" & Row(item, "UNKNOWN", unit, "UNKNOWN", "Error " & Err.Number & ": " & Err.Description) & "]"
End Function

Dim wmi, rows, a, b, item, idleA, idleB, tsA, tsB, cpu, status
Dim cpus, p, model, sockets, cores, logical, coresList, logicalList, haveCores, message
Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
If Err.Number <> 0 Then
    WScript.Echo Fail("cpu_usage", "percent")
    WScript.Quit 0
End If

' Raw counters differenced over three seconds: the formatted class answers 0 on its first read
' after the provider has gone idle, and the PowerShell script averages three one-second samples.
For Each item In wmi.ExecQuery("SELECT PercentProcessorTime, Timestamp_Sys100NS FROM Win32_PerfRawData_PerfOS_Processor WHERE Name='_Total'")
    idleA = CDbl(item.PercentProcessorTime): tsA = CDbl(item.Timestamp_Sys100NS)
Next
WScript.Sleep 3000
For Each item In wmi.ExecQuery("SELECT PercentProcessorTime, Timestamp_Sys100NS FROM Win32_PerfRawData_PerfOS_Processor WHERE Name='_Total'")
    idleB = CDbl(item.PercentProcessorTime): tsB = CDbl(item.Timestamp_Sys100NS)
Next
If Err.Number <> 0 Or IsEmpty(tsB) Or tsB <= tsA Then
    If Err.Number = 0 Then Err.Raise 1, , "Win32_PerfRawData_PerfOS_Processor _Total gave no second sample"
    WScript.Echo Fail("cpu_usage", "percent")
    WScript.Quit 0
End If
' PercentProcessorTime in the raw class counts idle time (a 100 ns timer, inverted).
cpu = (1 - (idleB - idleA) / (tsB - tsA)) * 100
If cpu < 0 Then cpu = 0
If cpu > 100 Then cpu = 100
If cpu >= 90 Then
    status = "CRITICAL"
ElseIf cpu >= 80 Then
    status = "WARNING"
Else
    status = "OK"
End If

' One Win32_Processor per socket on a patched 2003 (KB932370), one per logical CPU without it - and
' then NumberOfCores does not exist. Only what is read is written: no cores are claimed then.
' Named columns, never SELECT *: on a 16-CPU 2003 host `SELECT *` took 16 s (LoadPercentage is
' measured per processor), past half of this metric's 30 s; `SELECT Name` takes milliseconds.
sockets = 0: cores = 0: logical = 0: coresList = "": logicalList = "": haveCores = True: model = ""
For Each p In wmi.ExecQuery("SELECT Name FROM Win32_Processor")
    sockets = sockets + 1
    If model = "" Then model = Trim(p.Name)
Next
' Asked apart: naming a property this Windows lacks fails the whole query, not just the column.
Err.Clear
Set cpus = wmi.ExecQuery("SELECT DeviceID, NumberOfCores, NumberOfLogicalProcessors FROM Win32_Processor")
For Each p In cpus
    Dim n, l
    n = p.NumberOfCores
    l = p.NumberOfLogicalProcessors
    If Err.Number <> 0 Or IsNull(n) Or IsEmpty(n) Then
        haveCores = False
    Else
        cores = cores + CLng(n): logical = logical + CLng(l)
        If coresList <> "" Then coresList = coresList & "+": logicalList = logicalList & "+"
        coresList = coresList & CStr(n): logicalList = logicalList & CStr(l)
    End If
Next
If Err.Number <> 0 Then haveCores = False
Err.Clear
If haveCores Then
    message = "Average CPU usage is " & Num(cpu) & " percent. model=" & model & ", sockets=" & sockets & _
              ", cores=" & cores & ", cores_per_socket=" & coresList & ", logical_per_socket=" & logicalList & _
              ", logical_cpus=" & logical
Else
    logical = sockets
    message = "Average CPU usage is " & Num(cpu) & " percent. model=" & model & ", logical_cpus=" & logical & _
              " (this Windows lists one Win32_Processor per logical CPU and no core counts)"
End If
rows = Row("cpu_usage", Num(cpu), "percent", status, message)

' Queue length is the Windows stand-in for load average, as in the PowerShell script.
Err.Clear
Dim queue, queueStatus
For Each item In wmi.ExecQuery("SELECT ProcessorQueueLength FROM Win32_PerfRawData_PerfOS_System")
    queue = CDbl(item.ProcessorQueueLength)
Next
If Err.Number <> 0 Or IsEmpty(queue) Then
    rows = rows & "," & Row("processor_queue_length", "UNKNOWN", "threads", "UNKNOWN", "Error " & Err.Number & ": " & Err.Description)
Else
    queueStatus = "OK"
    If logical > 0 And queue >= 2 * logical Then queueStatus = "WARNING"
    rows = rows & "," & Row("processor_queue_length", Num(queue), "threads", queueStatus, _
        "Processor queue length is " & Num(queue) & " over " & logical & " logical CPUs.")
End If
WScript.Echo "[" & rows & "]"
