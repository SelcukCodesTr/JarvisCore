$key = 'HKLM:\SOFTWARE\EpicGames\Unreal Engine\5.8'
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name InstalledDirectory -Value 'C:\UnrealEngine\UE_5.8\'
Get-ItemProperty $key | Select-Object InstalledDirectory
