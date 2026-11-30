#!/usr/bin/env bash
# The release check: every lab test and DR drill, in dependency order, each regenerating its
# report. Switches the RAM profile per phase (scripts/lab-profile.sh):
#   cluster - storage path failover, cluster validation report, cluster failover (hard node power-off)
#   backup  - hardened repository probes, restore test (full VM and file-level restore)
#   dr      - the three DR drills (deleted files, ransomware, failed DC)
# Takes about 85 min and is disruptive: a node is powered off, hq-app01 is replaced by its restore,
# hq-dc01 by its own. Exit code: number of failed suites.
#
# Usage: scripts/test-all.sh 2>&1 | tee test-all.log
set -uo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PHASES=(
  "cluster:storage-path-test cluster-report cluster-failover-test"
  "backup:backup-hardening-test backup-restore-test"
  "dr:dr-drill.sh files|dr-drill.sh ransomware|dr-drill.sh dc"
)
failed=0
total=0
start=$(date +%s)

run() { # <label> <command...>
  local label="$1" t
  shift
  echo "=== ${label}"
  t=$(date +%s)
  total=$((total + 1))
  if "$@"; then
    echo "=== ${label}: PASS in $(($(date +%s) - t)) s"
  else
    echo "=== ${label}: FAIL in $(($(date +%s) - t)) s"
    failed=$((failed + 1))
  fi
}

echo "=== release check at $(git -C "${ROOT}" rev-parse --short HEAD) - $(date -Is)"
for phase in "${PHASES[@]}"; do
  profile="${phase%%:*}"
  echo "=== profile ${profile}"
  "${ROOT}/scripts/lab-profile.sh" "${profile}"
  # Wait for WinRM/SSH on everything the phase needs before the first test.
  "${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" -I "${ROOT}/tests/lib/wait_ready.py" "${profile}" || {
    echo "=== profile ${profile}: hosts not ready"
    failed=$((failed + 1))
    continue
  }
  if [[ "${profile}" == dr ]]; then
    IFS='|' read -ra cmds <<<"${phase#*:}"
    for c in "${cmds[@]}"; do
      read -ra argv <<<"${c}"
      run "${c}" "${ROOT}/scripts/${argv[0]}" "${argv[@]:1}"
    done
  else
    for s in ${phase#*:}; do
      run "${s}" "${ROOT}/scripts/${s}.sh"
    done
  fi
done
echo "=== ${total} suites, ${failed} failed, $((($(date +%s) - start) / 60)) min"
exit "${failed}"
