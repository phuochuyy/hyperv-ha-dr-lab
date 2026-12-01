#!/usr/bin/env bash
# A capacity run (companion ADR-0006): start a RAM profile from a cold, swap-free lab, record host
# memory throughout, time the boot storm until the profile's services answer, run a workload, and
# write docs/capacity/<label>.md. Used for the zram A/B test and for the `full` profile evidence.
#
# Timings here compare host configurations under the same load. They are not RTO evidence: RTOs
# come from runs without memory pressure (scripts/test-all.sh logs the pressure per suite).
#
# Usage: scripts/capacity-run.sh <label> <profile> [suite ...]   e.g.
#        scripts/capacity-run.sh full-zram full cluster-report backup-restore-test
# Exit code: number of failed steps (the memory guardrail counts as one).
set -uo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
LAB_MEM="${LAB_MEM:-$(dirname "${ROOT}")/enterprise-ad-network-lab/scripts/host/lab-mem.py}"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python"
STATE_DIR="${XDG_STATE_HOME:-${HOME}/.local/state}/lab"

[[ $# -ge 2 ]] || { sed -n '2,12p' "$0" >&2; exit 64; }
label="$1" profile="$2"
shift 2
[[ "${label}" =~ ^[a-z0-9-]+$ ]] || { echo "error: label must be [a-z0-9-]" >&2; exit 64; }
[[ -x "${LAB_MEM}" ]] || { echo "error: ${LAB_MEM} not found (companion repo)" >&2; exit 1; }
mkdir -p "${STATE_DIR}" "${ROOT}/docs/capacity"
out="${ROOT}/docs/capacity/${label}.md"
mem_log="${STATE_DIR}/capacity-${label}-$(date +%Y%m%d-%H%M).jsonl"
failed=0
steps=()

step() { # <name> <command...>: run, time, record a table row
  local name="$1" t rc
  shift
  echo "=== ${name}"
  t=$(date +%s)
  "$@"
  rc=$?
  steps+=("| ${name} | $(($(date +%s) - t)) s | $([[ ${rc} -eq 0 ]] && echo PASS || echo FAIL) |")
  [[ ${rc} -eq 0 ]] || failed=$((failed + 1))
  return "${rc}"
}

echo "=== capacity run ${label}: profile ${profile}, workload: ${*:-none} - $(date -Is)"
# Cold start: stopping every VM empties the swap they held, so each run starts from the same state.
"${ROOT}/scripts/lab-profile.sh" off
swaps="$(awk 'NR > 1 {printf "%s %s, ", $1, $5}' /proc/swaps)"
"${LAB_MEM}" watch --out "${mem_log}" &
watch_pid=$!
trap 'kill -INT "${watch_pid}" 2>/dev/null' EXIT

if step "start profile ${profile}" "${ROOT}/scripts/lab-profile.sh" "${profile}" &&
  step "boot storm until ready" "${PY}" -I "${ROOT}/tests/lib/wait_ready.py" "${profile}"; then
  for s in "$@"; do
    step "${s}" "${ROOT}/scripts/${s}.sh"
  done
fi
kill -INT "${watch_pid}" && wait "${watch_pid}"
trap - EXIT

( # a subshell: its exit status is the guardrail verdict, and it must not end the script
  "${LAB_MEM}" report "${mem_log}" --title "Capacity run: ${label}"
  guard=$?
  echo "## Workload"
  echo
  echo "Profile \`${profile}\`, started cold at $(date -d "@$(head -c 200 "${mem_log}" | jq -r .ts)" -Is)."
  echo "Host swap devices (name, priority): ${swaps%, }. vm.swappiness $(cat /proc/sys/vm/swappiness)."
  echo
  echo "| Step | Duration | Result |"
  echo "| --- | --- | --- |"
  printf '%s\n' "${steps[@]}"
  exit "${guard}"
) >"${out}"
guard=$?
[[ ${guard} -eq 0 ]] || failed=$((failed + 1))
echo "=== ${label}: ${failed} failed step(s); memory guardrail $([[ ${guard} -eq 0 ]] && echo PASS || echo FAIL); report ${out}"
exit "${failed}"
