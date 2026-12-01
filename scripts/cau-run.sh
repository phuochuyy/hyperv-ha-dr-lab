#!/usr/bin/env bash
# Cluster-Aware Updating, now and measured (issue #24): the CAU clustered role patches both
# Hyper-V nodes one at a time while hq-san01 pings and HTTP-checks every guest; writes
# docs/cau/run-report.md. Installs real updates and reboots each node once (the guests move).
# Needs the cluster profile and playbooks/cau.yml applied.
#
# Usage: scripts/cau-run.sh [--force-drain]
#   --force-drain: rehearsal without updates - each node goes through what CAU does to it
#   (pre gate, drain, reboot, resume with failback, post gate), driven by the cluster cmdlets.
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has pywinrm and PyYAML
REPORT="${REPORT:-${ROOT}/docs/cau/run-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/cau/run.py" "${REPORT}" "$@"
