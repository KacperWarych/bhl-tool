#!/bin/sh
# End-to-end demo on a fresh database with synthetic data. Fully offline.
# Usage: sh scripts/demo.sh [db-path]   (default data/demo.sqlite; it is recreated)
set -u
DB="${1:-data/demo.sqlite}"
run() { echo "\$ python3 -m coordinator $*"; python3 -m coordinator --db "$DB" "$@"; echo "  -> exit $?"; }

mkdir -p "$(dirname "$DB")"
rm -f "$DB" "$DB-wal" "$DB-shm"
run init --point-id PA --point-name "Aid point A (demo)"
run seed-demo
run tasks
run check PA-T0002                            # WAT-1: ranked by rule; Anna (same stairwell) shown as excluded strong candidate
run propose PA-T0001 --as demo-staff          # SEN-2: only verified medical/care, vetted
run accept PA-T0001 PA-V0002 --as demo-staff  # Marek was not proposed: refused
run accept PA-T0001 PA-V0001 --as demo-staff  # Anna accepted by a human
run done PA-T0001 --as demo-staff             # refused: not started yet (invalid transition)
run start PA-T0001 --as demo-staff            # Anna checks out
run not-done PA-T0001 --as demo-staff --reason "no answer at the door"   # back to the queue
run queue                                     # PA-T0001 keeps its original queue age
run propose PA-T0003 --as demo-staff          # INFO-2: anyone available
run refuse PA-T0003 PA-V0002 --as demo-staff --reason "already on a night shift"
run accept PA-T0003 PA-V0004 --as demo-staff
run start PA-T0003 --as demo-staff
run done PA-T0003 --as demo-staff
run volunteers                                # reliability: Anna 0%, Piotr 100%, Marek's refusal not counted
run check PA-T0005                            # LOG-3: Zofia is id_checked only, nobody eligible
run create-task OTHER --as demo-staff --start 2026-12-06T10:00 --end 2026-12-06T11:00 \
    --description "restart the generator in the basement"   # refused: hard exclusion
run audit
