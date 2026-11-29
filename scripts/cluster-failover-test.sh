#!/usr/bin/env bash
# Cluster failover test: live migration of every guest under continuous ping, then a hard
# power-off of hq-hv01 with a guest on it, recovery and failback; write
# docs/cluster/failover-test-report.md. DISRUPTIVE: hq-hv01 is powered off for a few minutes.
#
# Usage: scripts/cluster-failover-test.sh
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has pywinrm and PyYAML
REPORT="${REPORT:-${ROOT}/docs/cluster/failover-test-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/cluster_failover/run.py" "${REPORT}"
