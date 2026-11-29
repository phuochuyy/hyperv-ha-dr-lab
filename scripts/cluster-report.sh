#!/usr/bin/env bash
# Cluster validation report: parse the Test-Cluster report the failover_cluster role produced
# before creating hq-hvc01, add the live cluster state; write docs/cluster/validation-report.md.
#
# Usage: scripts/cluster-report.sh
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has pywinrm
REPORT="${REPORT:-${ROOT}/docs/cluster/validation-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/cluster/report.py" "${REPORT}"
