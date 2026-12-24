@echo off
setlocal
title Stop Skyglass

powershell -NoProfile -Command ^
  "$target = (Resolve-Path '%~dp0main.py').Path; " ^
  "$procs = @(Get-CimInstance Win32_Process | Where-Object { ($_.Name -match '^pythonw?\.exe$') -and $_.CommandLine -and ($_.CommandLine.ToLower().Contains($target.ToLower()) -or $_.CommandLine -match 'skyglass.*main\.py') }); " ^
  "if ($procs.Count -eq 0) { Write-Host 'Skyglass is not running.'; exit 0 }; " ^
  "foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; " ^
  "Write-Host ('Stopped Skyglass (' + $procs.Count + ' process(es)).')"

timeout /t 2 >nul
exit /b 0
