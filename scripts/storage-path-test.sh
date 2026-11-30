#!/usr/bin/env bash
# Storage path failover test: unplug each iSCSI fabric NIC of hq-hv01 in turn (Proxmox
# link_down) during verified I/O; write docs/storage/path-failover-report.md. Needs the
# cluster profile (scripts/lab-profile.sh cluster) and playbooks/storage.yml applied. Works
# before the cluster exists and after (through the Cluster Shared Volume).
#
# Usage: scripts/storage-path-test.sh
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has pywinrm
REPORT="${REPORT:-${ROOT}/docs/storage/path-failover-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/storage/run.py" "${REPORT}"
