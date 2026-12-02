#!/usr/bin/env bash
# DR drills (issue #9). Each drill causes a real failure in the lab, recovers from it with Veeam,
# verifies the result and measures RTO and RPO. It writes docs/dr/<drill>-report.md, and the RTO/RPO
# table in README.md is regenerated from the reports.
#
#   files       a folder deleted from a share (file-level restore)
#   dc          hq-dc01 lost: power cut and its disk gone (non-authoritative restore from the agent backup)
#   ransomware  a share encrypted, the Veeam server taken over (immutable backups, restore from a clean point)
#   offsite     the HQ repository lost (power cut) and the off-site copy attacked: restore from Branch (#25)
#
# Needs the `dr` profile (scripts/lab-profile.sh dr). Destructive for the drill data, and for hq-dc01's
# disk in the dc drill (the old disk is kept as unused0 until the drill has passed). The offsite drill
# powers hq-bkr01 off hard and starts it again, which spends its time-shift budget (issue #29).
#
# Usage: scripts/dr-drill.sh files|dc|ransomware|offsite|all|summary
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has pywinrm
declare -A DRILL=([files]=deleted_files [dc]=dc_restore [ransomware]=ransomware [offsite]=offsite)

run() {
  mkdir -p "${ROOT}/docs/dr"
  "${PY}" -I "${ROOT}/tests/dr/${DRILL[$1]}.py" "${ROOT}/docs/dr/$1-report.md"
}

case "${1:-}" in
  files | dc | ransomware | offsite) rc=0; run "$1" || rc=$? ;;
  all) rc=0; for d in files ransomware offsite dc; do run "${d}" || rc=1; done ;;
  summary) rc=0 ;;
  *) echo "usage: $(basename "$0") files|dc|ransomware|offsite|all|summary" >&2; exit 2 ;;
esac
"${PY}" -I "${ROOT}/tests/dr/summary.py" "${ROOT}/docs/dr" "${ROOT}/README.md"
exit "${rc}"
