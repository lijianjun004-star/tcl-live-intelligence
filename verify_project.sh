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
printf 'PASS | synthetic data only | no writeback | no deployment\n'
