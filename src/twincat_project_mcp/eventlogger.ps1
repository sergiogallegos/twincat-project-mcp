param(
    [Parameter(Mandatory)][string]$NetId,
    [Parameter(Mandatory)][ValidateSet('history', 'active')][string]$Query,
    [Parameter(Mandatory)][ValidateRange(1, 10)][int]$Limit
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

function Limit-DisplayText([string]$Value, [int]$Length) {
    if ([string]::IsNullOrEmpty($Value)) { return $null }
    if ($Value.Length -le $Length) { return $Value }
    # Leave room for the ellipsis without splitting a UTF-16 surrogate pair.
    $end = $Length - 1
    if ([char]::IsHighSurrogate($Value[$end - 1])) { $end-- }
    return $Value.Substring(0, $end) + [char]0x2026
}

function Read-AlarmTime($Item, [string]$Property) {
    # A provider can omit an optional transition time independently of the other fields.
    try {
        $time = $Item.$Property
        if ($time -gt 0) { return [datetime]::FromFileTimeUtc($time).ToString('o') }
    } catch { return $null }
    return $null
}

function Read-EventPage($Logger, [string]$Kind, [int]$MaxRows) {
    if (!$Logger.IsConnected) { throw 'EventLogger is disconnected.' }
    if ($Kind -eq 'history') {
        $collection = $Logger.GetLoggedEvents([uint32]($MaxRows + 1))
    } else {
        $collection = $Logger.ActiveAlarms
    }
    try {
        $count = $collection.Count
        if ($count -isnot [int] -or $count -lt 0) { throw 'Invalid collection count.' }
        $rows = @(for ($i = 0; $i -lt [Math]::Min($MaxRows, $count); $i++) {
            $item = $collection.get_Item($i)
            try {
                $raised = $item.FileTimeRaised
                $row = [ordered]@{
                    event_class = $item.EventClass.ToString()
                    event_id = $item.EventId
                    event_type = $item.EventType.ToString()
                    severity = $item.SeverityLevel.ToString()
                    raised_at = if ($raised -gt 0) { [datetime]::FromFileTimeUtc($raised).ToString('o') }
                    cleared_at = $null
                    confirmed_at = $null
                    source_id = $null
                    source_guid = $null
                    source_name = $null
                    text = $null
                    is_raised = $null
                    confirmation_state = $null
                }
                if ($row.event_type -eq 'Alarm') {
                    $row.cleared_at = Read-AlarmTime $item 'FileTimeCleared'
                    $row.confirmed_at = Read-AlarmTime $item 'FileTimeConfirmed'
                }
                if ($item.IsSourceInfoTypeSupported('SourceId')) { $row.source_id = $item.SourceId }
                if ($item.IsSourceInfoTypeSupported('SourceGuid')) { $row.source_guid = $item.SourceGuid.ToString() }
                if ($item.IsSourceInfoTypeSupported('SourceName')) { $row.source_name = Limit-DisplayText $item.SourceName 128 }
                # Localized display text can be missing even for a valid event.
                try { $row.text = Limit-DisplayText ($item.GetText(1033)) 256 } catch { $row.text = $null }
                if ($Kind -eq 'active') {
                    $row.is_raised = $item.IsRaised
                    $row.confirmation_state = $item.ConfirmationState.ToString()
                }
                $row
            } finally { $item.Dispose() }
        })
        if (!$Logger.IsConnected) { throw 'EventLogger disconnected during the read.' }
        return @{ count = $count; rows = $rows }
    } finally { $collection.Dispose() }
}

if ($MyInvocation.InvocationName -eq '.') { return }

$stage = 'load_library'
try {
    $root = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Beckhoff/TwinCAT/3.1/Components/TcEventloggerV2'
    $env:PATH = "$root/x64;$env:PATH"
    $null = [Reflection.Assembly]::LoadFrom((Join-Path $root 'v170/Beckhoff.TwinCAT.TcEventLoggerAdsProxy.Native.Interop.dll'))
    $logger = [TcEventLoggerAdsProxyLib.TcEventLogger]::new()
    try {
        $stage = 'open_connection'
        $logger.Connect($NetId)
        try {
            $stage = 'read_reply'
            $page = Read-EventPage $logger $Query $Limit
            $stage = 'close_connection'
        } finally { $logger.Disconnect() }
    } finally { $logger.Dispose() }
    [Console]::WriteLine(($page | ConvertTo-Json -Depth 4 -Compress))
} catch {
    $exception = $_.Exception.GetBaseException()
    $code = if ($exception.GetType().Name -eq 'NativeException') { [long]$exception.HResult -band 0xFFFFFFFFL }
    [Console]::WriteLine((@{ stage = $stage; native_code = $code } | ConvertTo-Json -Compress))
    exit 1
}
