param([string]$Worker)
. $Worker -NetId 192.0.2.7.1.1 -Query history -Limit 5

function New-EventFixture([string]$Type) {
    $record = [pscustomobject]@{
        EventType = $Type
        EventClass = [guid]'10000000-0000-0000-0000-000000000000'
        EventId = 7
        SeverityLevel = 'Warning'
        FileTimeRaised = [datetime]::UnixEpoch.ToFileTimeUtc()
    }
    $record | Add-Member ScriptMethod IsSourceInfoTypeSupported { return $false }
    $record | Add-Member ScriptMethod GetText { return 'Fixture' }
    $record | Add-Member ScriptMethod Dispose {}
    return $record
}

$alarm = New-EventFixture 'Alarm'
$alarm | Add-Member NoteProperty FileTimeCleared ([datetime]::UnixEpoch.AddSeconds(3).ToFileTimeUtc())
$alarm | Add-Member NoteProperty FileTimeConfirmed ([datetime]::UnixEpoch.AddSeconds(2).ToFileTimeUtc())
$message = New-EventFixture 'Message'
# Even a provider that returns numeric values here has no alarm transitions for a message.
$message | Add-Member NoteProperty FileTimeCleared $alarm.FileTimeCleared
$message | Add-Member NoteProperty FileTimeConfirmed $alarm.FileTimeConfirmed
$collection = [pscustomobject]@{ Count = 2; Items = @($alarm, $message) }
$collection | Add-Member ScriptMethod get_Item { param($index) return $this.Items[$index] }
$collection | Add-Member ScriptMethod Dispose {}
$logger = [pscustomobject]@{ IsConnected = $true; ActiveAlarms = $collection }
$logger | Add-Member ScriptMethod GetLoggedEvents { param($maxEntries) return $this.ActiveAlarms }
$history = Read-EventPage $logger history 5

$alarm.FileTimeCleared = 0
$alarm | Add-Member NoteProperty IsRaised $true
$alarm | Add-Member NoteProperty ConfirmationState 'Confirmed'
$collection.Count = 1
$active = Read-EventPage $logger active 5
$alarm.PSObject.Properties.Remove('FileTimeConfirmed')
$withoutConfirmationTime = Read-EventPage $logger active 5
@{ history = $history; active = $active; missing = $withoutConfirmationTime } |
    ConvertTo-Json -Depth 6 -Compress
