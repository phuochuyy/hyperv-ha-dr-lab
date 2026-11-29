#!/usr/bin/env bash
# Hardened repository test (issue #7): probes hq-bkr01 from the Veeam server, another server and
# the admin host, reads its state and Veeam's view of it, and writes a Markdown report. Read-only.
#
# Usage: scripts/backup-hardening-test.sh      (REPORT=<file> to write elsewhere)
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has pywinrm
REPORT="${REPORT:-${ROOT}/docs/backup/hardened-repo-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/backup/hardening.py" "${REPORT}"
