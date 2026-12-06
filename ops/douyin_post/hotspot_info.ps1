$ErrorActionPreference = "Continue"
[Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime] | Out-Null
[Windows.Networking.Connectivity.NetworkOperatorTetheringManager, Windows.Networking.Connectivity, ContentType = WindowsRuntime] | Out-Null

$p = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
if ($null -eq $p) { Write-Output "NO_PROFILE"; exit 1 }
Write-Output ("PROFILE=" + $p.ProfileName)

$m = [Windows.Networking.Connectivity.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($p)
$c = $m.GetCurrentTetheringConfiguration()
Write-Output ("SSID=" + $c.Ssid)
Write-Output ("KEY=" + $c.Passphrase)
Write-Output ("STATE=" + $m.TetheringOperationalState)
