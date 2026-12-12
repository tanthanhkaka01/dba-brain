$ErrorActionPreference = 'Stop'
# OS_FILESYSTEM_HEALTH (Windows): a local volume NTFS has marked dirty - the corruption it met and
# could not mend online. The dirty bit is what makes chkdsk run at the next boot (and on a big data
# volume a boot then takes hours), and it is set by the same I/O or metadata errors that end in
# SQL Server's 823 / 824: the volume to look at before the database reads the damage. The Linux
# script reads the same question there (a filesystem the kernel turned read-only).
#
# One row per local volume (Win32_Volume, DriveType 3) with a filesystem: value dirty / clean,
# dirty WARNING. Item: the drive letter, else the label, else the volume's device id.
# OS_VOLUMES names a JSON file that stands for the read in the tests; nothing sets it on a host.
$CimBudgetSeconds = 20
function New-MetricRow($Item, $Value, $Unit, $Status, $Message) {
    [ordered]@{ metric_item = [string]$Item; metric_value = [string]$Value; metric_unit = [string]$Unit; status = [string]$Status; message = [string]$Message }
}
try {
    $fixture = [Environment]::GetEnvironmentVariable('OS_VOLUMES')
    # Windows PowerShell's ConvertFrom-Json hands an array on as one object: ForEach-Object unrolls it.
    if ($fixture) { $volumes = @(Get-Content -Raw -Path $fixture | ConvertFrom-Json | ForEach-Object { $_ }) }
    else { $volumes = @(Get-CimInstance Win32_Volume -Filter 'DriveType = 3' -OperationTimeoutSec $CimBudgetSeconds) }
    $rows = @()
    foreach ($volume in $volumes) {
        if (-not $volume.FileSystem) { continue }
        $item = if ($volume.DriveLetter) { [string]$volume.DriveLetter } elseif ($volume.Label) { [string]$volume.Label } else { [string]$volume.DeviceID }
        $dirty = [bool]$volume.DirtyBitSet
        $value = if ($dirty) { 'dirty' } else { 'clean' }
        $status = if ($dirty) { 'WARNING' } else { 'OK' }
        $why = if ($dirty) { 'NTFS met corruption it could not mend online: chkdsk runs at the next boot - read the System log (Ntfs, disk, 55 / 98 / 153) and plan the check' } else { 'clean' }
        $freeGb = if ($volume.Capacity) { [math]::Round([double]$volume.FreeSpace / 1GB, 1) } else { 0 }
        $rows += New-MetricRow $item $value 'state' $status (
            "volume=$item, label=$($volume.Label), filesystem=$($volume.FileSystem), " +
            "capacity_gb=$([math]::Round([double]$volume.Capacity / 1GB, 1)), free_gb=$freeGb, dirty=$($dirty): $why")
    }
    if (-not $rows) { $rows = @(New-MetricRow 'volumes' 'none' 'state' 'OK' 'No local volume with a filesystem was found.') }
    ConvertTo-Json -InputObject @($rows) -Depth 4 -Compress
}
catch {
    $message = [string]$_.Exception.Message
    if ($message -match 'timed out|OperationTimeout') {
        ConvertTo-Json -InputObject @((New-MetricRow 'volumes' 'TIMEOUT' 'state' 'LOGGING' (
            "Win32_Volume did not answer in $CimBudgetSeconds s, so the volumes were not read this time. " +
            "A MONITORING gap on the host, not a volume fault. error=$message"))) -Depth 4 -Compress
    }
    else {
        ConvertTo-Json -InputObject @((New-MetricRow 'volumes' 'UNKNOWN' 'state' 'UNKNOWN' $message)) -Depth 4 -Compress
    }
}
