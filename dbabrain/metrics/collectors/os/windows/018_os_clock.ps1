# OS_CLOCK (2.1.0, 1.505): the host's own clock, read by the operating system - beside INSTANCE_CLOCK,
# which reads it through the database (the operator, 2026-12-09: *the time is read both ways, by SQL and
# by the OS*). One row in the clock contract: server_utc, utc_offset_minutes, time_zone. The metrics app
# times this script around its whole run and grades it against the reference NTP servers.
# Written for Windows PowerShell 3.0 (a Windows Server 2012 host runs it): no ConvertTo-Json depth
# quirks, no 5.0 cmdlets.
$ErrorActionPreference = 'Stop'
$zone = [TimeZoneInfo]::Local
$now = [DateTime]::UtcNow
$offset = [int][Math]::Round($zone.GetUtcOffset($now).TotalMinutes)
$name = ([string]$zone.Id) -replace '["\\]', ''
'[{"server_utc":"' + $now.ToString('yyyy-MM-dd HH:mm:ss.ffffff', [Globalization.CultureInfo]::InvariantCulture) +
    '","utc_offset_minutes":' + $offset + ',"time_zone":"' + $name + '"}]'
