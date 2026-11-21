Get-Process | Where-Object { $_.Name -like '*Epic*' } | Select-Object Name, Id
Write-Output '--- killing ---'
Get-Process | Where-Object { $_.Name -like '*Epic*' } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3
Write-Output '--- relaunching ---'
Start-Process 'C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe'
Start-Sleep -Seconds 5
Get-Process | Where-Object { $_.Name -like '*Epic*' } | Select-Object Name, Id
