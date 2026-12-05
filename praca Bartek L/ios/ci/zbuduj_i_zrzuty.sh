#!/usr/bin/env bash
# Uruchamiane przez .github/workflows/lilit-ios.yml na macOS. Lokalnie na Macu też działa:
#   bash "praca Bartek L/ios/ci/zbuduj_i_zrzuty.sh"
set -uo pipefail

IOS="$(cd "$(dirname "$0")/.." && pwd)"
CI="$IOS/ci"
WYNIK="$CI/wynik.txt"
LOG="$CI/build.log"
BUNDLE="pl.bhl.lilit"
mkdir -p "$CI/zrzuty"
rm -f "$CI"/zrzuty/*.png

# Najnowszy Xcode na maszynie (projekt wymaga Xcode 16+).
XC=$(ls -d /Applications/Xcode_*.app 2>/dev/null | sort -V | tail -1)
[ -n "$XC" ] && sudo xcode-select -s "$XC/Contents/Developer"
XCV=$(xcodebuild -version | head -1)

{
  echo "Commit: ${GITHUB_SHA:-lokalnie}"
  echo "Data:   $(date -u '+%Y-%m-%d %H:%M UTC')"
  echo "Xcode:  $XCV"
  echo
} > "$WYNIK"

echo "== Kompilacja ($XCV)"
xcodebuild -project "$IOS/Lilit.xcodeproj" -target Lilit -configuration Debug \
  -sdk iphonesimulator ARCHS=arm64 ONLY_ACTIVE_ARCH=NO \
  CODE_SIGNING_ALLOWED=NO SYMROOT="$IOS/build" build > "$LOG" 2>&1
KOD=$?

# Błędy i ostrzeżenia ze ścieżkami względnymi do repo.
KORZEN="$(cd "$IOS/../.." && pwd)/"
BLEDY=$(grep -E ": error: " "$LOG" | sed "s#$KORZEN##" | sort -u)
OSTRZ=$(grep -E ": warning: " "$LOG" | grep -v "/build/" | sed "s#$KORZEN##" | sort -u)

if [ $KOD -ne 0 ]; then
  {
    echo "WYNIK: BŁĄD KOMPILACJI (kod $KOD)"
    echo
    echo "== Błędy"
    if [ -n "$BLEDY" ]; then echo "$BLEDY"; else tail -60 "$LOG"; fi
    echo
    echo "== Ostrzeżenia"
    echo "${OSTRZ:-brak}"
  } >> "$WYNIK"
  # Adnotacje w GitHubie.
  echo "$BLEDY" | head -40 | while IFS= read -r l; do [ -n "$l" ] && echo "::error::$l"; done
  cat "$WYNIK"
  exit 1
fi

{
  echo "WYNIK: KOMPILACJA OK"
  echo
  echo "== Ostrzeżenia"
  echo "${OSTRZ:-brak}"
  echo
} >> "$WYNIK"

APP="$IOS/build/Debug-iphonesimulator/Lilit.app"

echo "== Symulator"
URZ=$(xcrun simctl list devices available -j | python3 -c '
import json,sys
d=json.load(sys.stdin)["devices"]
best=None
for rt,lst in d.items():
    if "iOS" not in rt: continue
    for x in lst:
        if x["name"].startswith("iPhone") and "Pro" in x["name"] and "Max" not in x["name"]:
            if best is None or rt>best[0]: best=(rt,x["udid"],x["name"])
print(best[1] if best else "")')
if [ -z "$URZ" ]; then
  echo "Zrzuty: brak symulatora iPhone na maszynie." >> "$WYNIK"
  exit 0
fi
xcrun simctl boot "$URZ" || true
xcrun simctl bootstatus "$URZ" -b
xcrun simctl status_bar "$URZ" override --time 9:41 --batteryState discharging --batteryLevel 62 \
  --cellularBars 0 --wifiBars 0 --operatorName "" || true
xcrun simctl location "$URZ" set 52.2318,21.0060 || true   # okolice pl. Defilad
xcrun simctl install "$URZ" "$APP"
xcrun simctl privacy "$URZ" grant location "$BUNDLE" || true

zrzut () {  # nazwa, argumenty startowe...
  local nazwa=$1; shift
  xcrun simctl terminate "$URZ" "$BUNDLE" >/dev/null 2>&1 || true
  xcrun simctl launch "$URZ" "$BUNDLE" "$@" >/dev/null
  sleep "${CZEKAJ:-6}"
  xcrun simctl io "$URZ" screenshot "$CI/zrzuty/$nazwa.png" >/dev/null
  echo "Zrzut: ci/zrzuty/$nazwa.png" >> "$WYNIK"
}

zrzut 1_zapis_pusty -startZakladka 0
zrzut 2_zapis_wypelniony -startZakladka 0 -demoProfil YES
zrzut 3_karta -startZakladka 1 -demoProfil YES
CZEKAJ=12 zrzut 4_mapa -startZakladka 2 -demoProfil YES

# Czy apka nie padła przy starcie.
if xcrun simctl spawn "$URZ" launchctl list 2>/dev/null | grep -q "$BUNDLE"; then
  echo "Apka działa po uruchomieniu wszystkich zakładek." >> "$WYNIK"
else
  echo "UWAGA: apka nie działa po ostatnim uruchomieniu (możliwy crash)." >> "$WYNIK"
fi
cat "$WYNIK"
