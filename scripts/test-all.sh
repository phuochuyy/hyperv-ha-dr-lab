#!/usr/bin/env bash
# The release check: every lab test and DR drill, in dependency order, each regenerating its
# report. Switches the RAM profile per phase (scripts/lab-profile.sh):
#   cluster - storage path failover, cluster validation report, cluster failover (hard node power-off),
#             CAU rehearsal (each node drained and rebooted under ping and HTTP probes)
#   backup  - restore verification (latest points booted isolated, heartbeat, application), restore
#             test (full VM and file-level restore)
#   dr      - hardened repository probes (both repositories: br-bkr01 runs in this profile only),
#             the four DR drills (deleted files, ransomware, HQ repository lost, failed DC)
# Takes about 100 min and is disruptive: a node is powered off, hq-app01 is replaced by its restore,
# hq-dc01 by its own. Exit code: number of failed suites (the memory guardrail counts as one).
#
# Host memory is recorded for the whole run (companion repo's lab-mem.py watch, ADR-0006) and
# summarized in docs/capacity/test-all.md. Each suite's log starts with the memory pressure at
# that moment, because a failover or restore time measured while the host swaps is not valid.
#
# Usage: scripts/test-all.sh 2>&1 | tee test-all.log
set -uo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
LAB_MEM="${LAB_MEM:-$(dirname "${ROOT}")/enterprise-ad-network-lab/scripts/host/lab-mem.py}"
STATE_DIR="${XDG_STATE_HOME:-${HOME}/.local/state}/lab"
PHASES=(
  "cluster:storage-path-test.sh|cluster-report.sh|cluster-failover-test.sh|cau-run.sh --force-drain"
  "backup:restore-verify.sh|backup-restore-test.sh"
  "dr:backup-hardening-test.sh|dr-drill.sh files|dr-drill.sh ransomware|dr-drill.sh offsite|dr-drill.sh dc"
)
failed=0
total=0
start=$(date +%s)

run() { # <label> <command...>
  local label="$1" t
  shift
  echo "=== ${label}"
  echo "=== memory pressure: $("${LAB_MEM}" pressure)"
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
[[ -x "${LAB_MEM}" ]] || { echo "error: ${LAB_MEM} not found (companion repo)" >&2; exit 1; }
mkdir -p "${STATE_DIR}" "${ROOT}/docs/capacity"
mem_log="${STATE_DIR}/test-all-$(date +%Y%m%d-%H%M).jsonl"
"${LAB_MEM}" watch --out "${mem_log}" &
watch_pid=$!
trap 'kill -INT "${watch_pid}" 2>/dev/null' EXIT
echo "=== memory samples: ${mem_log}"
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
  IFS='|' read -ra cmds <<<"${phase#*:}"
  for c in "${cmds[@]}"; do
    read -ra argv <<<"${c}"
    run "${c%.sh}" "${ROOT}/scripts/${argv[0]}" "${argv[@]:1}"
  done
done
kill -INT "${watch_pid}" && wait "${watch_pid}"
if "${LAB_MEM}" report "${mem_log}" --title "Host memory during the release check" \
  >"${ROOT}/docs/capacity/test-all.md"; then
  echo "=== memory guardrail: PASS (docs/capacity/test-all.md)"
else
  echo "=== memory guardrail: FAIL (docs/capacity/test-all.md)"
  failed=$((failed + 1))
fi
echo "=== ${total} suites, ${failed} failed, $((($(date +%s) - start) / 60)) min"
exit "${failed}"
