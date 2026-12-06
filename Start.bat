@echo off
rem Launch GIMapSync as administrator (asks via UAC), without a console window.
rem Uses the first Python on PATH that has PySide6, so a Python without GIMapSync's
rem packages (e.g. a fresh install that comes first on PATH) can't make the
rem launch fail silently. The WindowsApps stub is skipped: it may open the Store.
powershell -NoProfile -Command ^
 "$py = Get-Command python.exe -All -ErrorAction SilentlyContinue | ForEach-Object Source | Where-Object { $_ -notlike '*\WindowsApps\*' } | Where-Object { & $_ -c 'import PySide6' 2>$null; $LASTEXITCODE -eq 0 } | Select-Object -First 1;" ^
 "if (-not $py) { Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show('No Python with GIMapSync''s packages was found. Open a terminal in the GIMapSync folder and run: python -m pip install -r requirements.txt', 'GIMapSync'); exit 1 }" ^
 "Start-Process -FilePath (Join-Path (Split-Path $py) 'pythonw.exe') -ArgumentList '\"%~dp0gimapsync.py\"' -WorkingDirectory '%~dp0' -Verb RunAs"
