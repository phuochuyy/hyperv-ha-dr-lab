#!/usr/bin/env bash
# Restore test (issue #8): backs up known content, destroys it, restores it with Veeam (full VM
# restore of a clustered guest, file-level restore from an agent backup), verifies it and
# measures the RTO. Writes a Markdown report. Destructive for hq-app01 (it is replaced by its
# restore) and for one test file on hq-fs01.
#
# Usage: scripts/backup-restore-test.sh      (REPORT=<file> to write elsewhere)
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has pywinrm
REPORT="${REPORT:-${ROOT}/docs/backup/restore-test-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/backup/restore.py" "${REPORT}"
