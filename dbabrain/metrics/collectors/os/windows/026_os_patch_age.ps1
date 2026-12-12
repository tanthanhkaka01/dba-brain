$ErrorActionPreference = 'Stop'
# OS_PATCH_AGE (Windows): how long since the host last installed an update - the Linux script's
# question, item and limits. A Windows host months behind carries every security update since, and
# SQL Server's cumulative updates ride the same channel on many hosts.
#
# - last_patch: days since the last update Windows Update installed successfully (its own history,
#   Microsoft.Update.Session QueryHistory: read locally, no search, no network - the search fails over
#   WinRM and takes minutes); where that cannot be read, the newest hotfix's InstalledOn (Get-HotFix).
#   WARNING at OS_PATCH_WARN_DAYS (45), CRITICAL at OS_PATCH_CRITICAL_DAYS (90).
# The count of updates waiting is not read here: it needs the search above.
# OS_PATCH_HISTORY names a JSON file that stands for the history and OS_NOW for the clock in the tests;
# nothing sets them on a host.
$NotAPatch = 'Security Intelligence Update|Definition Update|Defender Antivirus|KB2267602|KB4052623|Malicious Software Removal Tool'
$NotAPatchClient = '^Windows Defender|^Acquisition|Store'
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
function Get-Setting($Name, $Default) {
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ($value) { return [double]$value }
    return [double]$Default
}
try {
    $warnDays = Get-Setting 'OS_PATCH_WARN_DAYS' 45
    $criticalDays = Get-Setting 'OS_PATCH_CRITICAL_DAYS' 90
    $nowText = [Environment]::GetEnvironmentVariable('OS_NOW')
    $now = if ($nowText) { ([DateTime]::Parse($nowText, [Globalization.CultureInfo]::InvariantCulture)).ToUniversalTime() } else { [DateTime]::UtcNow }
    $last = $null
    $title = ''
    $source = ''
    $historyError = ''
    try {
        $fixture = [Environment]::GetEnvironmentVariable('OS_PATCH_HISTORY')
        if ($fixture) {
            $entries = @(Get-Content -Raw -Path $fixture | ConvertFrom-Json | ForEach-Object { $_ })
            foreach ($entry in $entries) { $entry.Date = ([DateTime]::Parse([string]$entry.Date, [Globalization.CultureInfo]::InvariantCulture)).ToUniversalTime() }
        }
        else {
            $searcher = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
            $count = $searcher.GetTotalHistoryCount()
            $entries = @(if ($count -gt 0) { $searcher.QueryHistory(0, [math]::Min($count, 1000)) })
        }
        # Operation 1 is an installation; ResultCode 2 succeeded, 3 succeeded with errors. Defender's
        # definitions (daily) and Store apps (ClientApplicationID Acquisition...) are content, not patches:
        # counted, every host would read 0 days for ever (this PC, 2026-12-11). 1000 entries back, as the
        # definitions alone fill 200 in half a year.
        $installed = @($entries | Where-Object { [int]$_.Operation -eq 1 -and ([int]$_.ResultCode -eq 2 -or [int]$_.ResultCode -eq 3) -and
                ([string]$_.Title) -notmatch $NotAPatch -and ([string]$_.ClientApplicationID) -notmatch $NotAPatchClient } |
            Sort-Object { [DateTime]$_.Date } -Descending)
        if ($installed) {
            $last = ([DateTime]$installed[0].Date).ToUniversalTime()
            $title = [string]$installed[0].Title
            $source = 'Windows Update history'
        }
    }
    catch { $historyError = [string]$_.Exception.Message }
    if (-not $last -and -not [Environment]::GetEnvironmentVariable('OS_PATCH_HISTORY')) {
        $hotfix = @(Get-HotFix | Where-Object { $_.InstalledOn } | Sort-Object InstalledOn -Descending | Select-Object -First 1)
        if ($hotfix) {
            $last = ([DateTime]$hotfix[0].InstalledOn).ToUniversalTime()
            $title = [string]$hotfix[0].HotFixID
            $source = 'Get-HotFix'
        }
    }
    if (-not $last) {
        $why = if ($historyError) { "Windows Update history: $historyError" } else { 'no installed update is recorded' }
        $rows = @(New-MetricRow 'last_patch' 'UNKNOWN' 'days' 'UNKNOWN' "The last update cannot be dated: $why.")
    }
    else {
        $days = [math]::Max(0, [math]::Floor(($now - $last).TotalDays))
        $status = if ($days -ge $criticalDays) { 'CRITICAL' } elseif ($days -ge $warnDays) { 'WARNING' } else { 'OK' }
        $rows = @(New-MetricRow 'last_patch' $days 'days' $status (
            "last_patch=$($last.ToString('yyyy-MM-ddTHH:mm:ssZ')), days=$days, update=$title, source=$source, " +
            "warn_at_days=$warnDays, critical_at_days=$criticalDays"))
    }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    ConvertTo-Json -InputObject @((New-MetricRow 'last_patch' 'UNKNOWN' 'days' 'UNKNOWN' $_.Exception.Message)) -Depth 4 -Compress
}
