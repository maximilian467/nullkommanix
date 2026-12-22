@echo off
cd /d "%~dp0"
set "PRUEF=import sys; sys.exit(sys.version_info < (3, 10))"
py -3 -c "%PRUEF%" >nul 2>nul && (py -3 -X utf8 -m ebilanz %* & goto ende)
python -c "%PRUEF%" >nul 2>nul && (python -X utf8 -m ebilanz %* & goto ende)
echo Es fehlt Python 3.10 oder neuer. Es ist kostenlos:
echo https://www.python.org/downloads/
:ende
if errorlevel 1 pause
