#!/usr/bin/env bash
# Automated restore verification (issue #26, ADR-0007): boots the latest restore point of each
# clustered guest with Instant VM Recovery, isolated (NICs disconnected), checks the Hyper-V
# heartbeat and the application's own report through KVP, runs Veeam's backup health check, and
# removes the copies. Appends to docs/backup/verify-history.md. Needs the `backup` profile.
#
#   --prove-detection  first take a backup of deliberately bad guests (hq-app01: application
#                      disabled at boot; hq-app02: unbootable), check that both are caught,
#                      repair them, then verify a fresh backup. Changes only the guests' next
#                      boot, and puts it back right after the backup.
#
# Scheduled: scripts/systemd/restore-verify.timer (weekly, on the admin host).
#
# Usage: scripts/restore-verify.sh [--prove-detection]      (REPORT=<file> to write elsewhere)
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has pywinrm
if [[ "${1:-}" == "--prove-detection" ]]; then
  REPORT="${REPORT:-${ROOT}/docs/backup/verify-detection-report.md}"
else
  REPORT="${REPORT:-${ROOT}/docs/backup/verify-report.md}"
fi

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/backup/verify.py" "${REPORT}" "$@"
