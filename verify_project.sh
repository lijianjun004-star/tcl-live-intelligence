#!/usr/bin/env bash
# Run in a local checkout or a Codespace. No authentication, upload or scheduler.
set -euo pipefail
cd -- "$(dirname -- "$0")"
export PYTHONDONTWRITEBYTECODE=1
umask 077
sha256sum -c SHA256SUMS --quiet
printf 'Runner: '
if test "${CODESPACES:-false}" = true; then echo 'GitHub Codespaces (environment marker only)'; else echo 'ordinary shell'; fi
printf 'Revision: '
git rev-parse HEAD 2>/dev/null || echo 'ZIP export'
python3 --version
node --version
bash verify_candidate.sh
python3 -B -m unittest discover -s tests -p 'test_dashboard.py' -v
python3 -B -m unittest discover -s tests -p 'test_end_to_end.py' -v
python3 -B tests/astra_independent.py .
python3 -B tests/independent_p031.py .
python3 -B -m unittest discover -s tests -p 'test_link.py' -v
python3 -B tests/independent_link.py .
python3 -B tests/independent_time.py .
python3 -B -m unittest discover -s tests -p "test_exports.py" -v
node tests/ui_smoke.cjs
python3 -B -m unittest -v test_sales_feed test_feishu_target test_safety_gate test_daily
python3 -B -m unittest -v test_operator_bridge test_model_view
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT
python3 -B demo_day.py "$scratch/out"
for pass in first replay; do
  python3 -B daily.py --config examples/day.synthetic.json --state "$scratch/state.db" --out "$scratch/$pass"
done
printf 'PASS | synthetic data only | no writeback | no deployment\n'
