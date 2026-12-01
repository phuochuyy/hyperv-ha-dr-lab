#!/usr/bin/env bash
# The hardened repository's time-shift lock (issue #29): check it, or reset it after the cause is
# verified. Read docs/runbooks/hardened-repo-time-lock.md first.
#
#   check  the lock, the 24 h budget used (moveTime), mutable backup files, the clock offset, and
#          the VM's power-off windows from the Proxmox task log to compare with moveTime.
#          Exit 1 if locked.
#   reset  remove the lock and restart the Data Mover - refused unless --i-verified-the-cause is
#          given AND the repository clock is within 1 s of the firewall's NTP. Never automatic.
#
# Usage: scripts/hardened-repo-time-lock.sh check
#        scripts/hardened-repo-time-lock.sh reset --i-verified-the-cause
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python"
exec "${PY}" -I "${ROOT}/tests/lib/repo_lock.py" "$@"
