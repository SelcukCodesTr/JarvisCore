Get-Process | Where-Object { $_.Name -like '*Epic*' } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3
Start-Process 'C:\Program Files\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe'
Start-Sleep -Seconds 10
Get-Process EpicGamesLauncher -ErrorAction SilentlyContinue | Select-Object Name, Id
Write-Output '---dat after restart---'
Get-Content 'C:\ProgramData\Epic\UnrealEngineLauncher\LauncherInstalled.dat'
