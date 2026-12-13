#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
python3 -B -m unittest discover -s tests -p 'test_shift_time.py' -v
python3 -B -m unittest discover -s tests -p 'test_phone_fallback.py' -v
python3 -B -m unittest test_trial_xlsx -v
python3 -B 经营核算.py --input examples/demo-input.json --as-of 2026-12-14T01:00:00+08:00 --out "$work/result"
python3 -B export_trial.py --file examples/demo-input.json --as-of 2026-12-14T01:00:00+08:00 --out "$work/trial.xlsx"
python3 -B batch_receipt.py "$work"
