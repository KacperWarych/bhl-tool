@echo off
rem Dwuklik w Eksploratorze: uruchamia pulpit koordynatora (python start.py).
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PY=
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PY=python"
if not defined PY python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PY=python3"
if not defined PY (
  echo Nie znalazlem Pythona 3.9 lub nowszego.
  echo.
  echo Zainstaluj go z https://www.python.org/downloads/windows/
  echo i zaznacz "Add python.exe to PATH". Potem kliknij ten plik jeszcze raz.
  echo.
  echo Na razie otwieram statyczny podglad pulpitu, bez serwera.
  if exist "praca Bartek L\pulpit_podglad.html" start "" "praca Bartek L\pulpit_podglad.html"
  pause
  exit /b 1
)
if not exist start.py (
  echo Brak pliku start.py w tym folderze. Pobierz najnowsza wersje repozytorium.
  pause
  exit /b 1
)
echo Python: %PY%
%PY% start.py %*
pause
