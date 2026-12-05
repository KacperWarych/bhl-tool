#!/bin/sh
# Adapt the configured Piper CLI to the app's 16 kHz WAV smoke check.
set -eu

if [ "$#" -ne 4 ] || [ "$1" != "--model" ] || [ "$3" != "--output_file" ]; then
    echo "Usage: piper_macos.sh --model MODEL --output_file WAV" >&2
    exit 2
fi

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
piper_python=${BHL_PIPER_PYTHON:-"$project_root/data/voice/piper-env/bin/python"}
temp_dir=$(mktemp -d)
trap 'rm -rf "$temp_dir"' EXIT

"$piper_python" -m piper -m "$2" -f "$temp_dir/speech.wav" \
    --noise-scale 0 --noise-w-scale 0 --sentence-silence 0.3
/usr/bin/afconvert -f WAVE -d LEI16@16000 -c 1 "$temp_dir/speech.wav" "$4"
