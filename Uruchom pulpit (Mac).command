#!/bin/bash
# Dwuklik w Finderze: uruchamia pulpit koordynatora (python3 start.py).
# Gdy macOS zablokuje plik: prawy przycisk > Otwórz > Otwórz.
cd "$(dirname "$0")" || exit 1

PODGLAD="praca Bartek L/pulpit_podglad.html"

zatrzymaj() {
  echo
  echo "Naciśnij Enter, żeby zamknąć to okno."
  read -r _
  exit "$1"
}

# Szukamy prawdziwego Pythona 3.9+. /usr/bin/python3 na Macu bez narzędzi
# Xcode to tylko atrapa, która otwiera okno instalacji, więc pomijamy ją wtedy.
PY=""
for kandydat in /opt/homebrew/bin/python3 /usr/local/bin/python3 \
                /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
                "$(command -v python3 2>/dev/null)" /usr/bin/python3; do
  [ -n "$kandydat" ] && [ -x "$kandydat" ] || continue
  if [ "$kandydat" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
    continue
  fi
  if "$kandydat" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    PY="$kandydat"
    break
  fi
done

if [ -z "$PY" ]; then
  echo "Nie znalazłem Pythona 3.9 lub nowszego na tym Macu."
  echo
  echo "Najprościej: pobierz instalator z https://www.python.org/downloads/macos/"
  echo "(ok. 45 MB, bez Xcode), zainstaluj i kliknij ten plik jeszcze raz."
  echo
  echo "Na razie otwieram statyczny podgląd pulpitu (bez serwera)."
  [ -f "$PODGLAD" ] && open "$PODGLAD"
  zatrzymaj 1
fi

if [ ! -f start.py ]; then
  echo "Brak pliku start.py w tym folderze. Pobierz najnowszą wersję repozytorium."
  zatrzymaj 1
fi

echo "Python: $PY ($("$PY" --version 2>&1))"
"$PY" start.py "$@"
zatrzymaj $?
