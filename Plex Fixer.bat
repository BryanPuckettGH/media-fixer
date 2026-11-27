@echo off
rem Plex Fixer for Windows: double-click this file.
rem
rem It asks which movie folder to check, then runs a READ-ONLY scan and opens
rem the report in your web browser. Nothing in the movie folder is changed.
rem From a Command Prompt you can also give the folder:  "Plex Fixer.bat" "D:\Movies"

setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
title Plex Fixer
chcp 65001 >nul 2>nul
set "PYTHONUTF8=1"
set "CODE=0"

echo ==================================================================
echo  Plex Fixer - checks your movie library and writes a report.
echo  It only reads. Nothing in your movie folder is changed.
echo ==================================================================
echo.

rem 1. Python 3.9 or newer: the "py" launcher first, then "python".
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto have_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto have_python
echo Python 3, version 3.9 or newer, was not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
echo then double-click Plex Fixer again.
set "CODE=1"
goto finish

:have_python
rem 2. Which movie folder?
set "FOLDER=%~1"
if defined FOLDER goto have_folder
echo Choose your movie folder in the window that opens
echo - the folder that holds all your movie folders...
for /f "usebackq delims=" %%F in (`powershell -NoProfile -STA -ExecutionPolicy Bypass -Command "Add-Type -AssemblyName System.Windows.Forms; [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true}; $d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description = 'Choose your Plex movie folder, the one that holds all the movie folders. Plex Fixer only reads it.'; $d.ShowNewFolderButton = $false; if ($d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"`) do set "FOLDER=%%F"
if defined FOLDER goto have_folder
echo No folder was chosen, so nothing was done.
goto finish

:have_folder
echo.
echo Movie folder: "%FOLDER%"
echo.

rem 3. Scan (read-only)
%PY% -m plexfixer scan "%FOLDER%"
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="3" goto show_result

echo.
set "ANSWER="
set /p "ANSWER=Scan without checking the video files, guessing quality from the names? [y/N] "
if /i "%ANSWER%"=="y" goto run_no_probe
if /i "%ANSWER%"=="yes" goto run_no_probe
goto show_result

:run_no_probe
%PY% -m plexfixer scan "%FOLDER%" --no-probe
set "CODE=%ERRORLEVEL%"

:show_result
echo.
if "%CODE%"=="0" echo Finished. If the report did not open by itself, double-click report.html in the folder shown after "Report:" above.
if "%CODE%"=="130" echo Stopped. Nothing was changed.
if not "%CODE%"=="0" if not "%CODE%"=="130" echo Plex Fixer stopped with a problem, code %CODE%. Nothing was changed.

:finish
echo.
pause
exit /b %CODE%
