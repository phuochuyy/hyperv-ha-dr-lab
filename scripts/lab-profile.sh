#!/usr/bin/env bash
# Switch the lab to a RAM profile (docs/architecture.md, "RAM budget"): start the profile's VMs
# in order, shut down (cleanly, through the guest) the lab VMs that are not in it. VMs that do not
# exist yet are skipped. Talks to the Proxmox API with the Terraform token.
#
# Usage: scripts/lab-profile.sh status|off|core|cluster|dr|backup|ad-lab|full
#
# Before anything is stopped or started, the companion repo's memory guardrail checks that the
# profile's VMs fit the host's memory budget (lab-mem.py preflight, companion ADR-0006). A profile
# that does not fit is refused, and the running lab is left untouched.
set -euo pipefail

TOKEN_FILE="${TOKEN_FILE:-${HOME}/.config/pve/terraform-token.json}"
API="https://127.0.0.1:8006/api2/json/nodes/pve"
ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
LAB_MEM="${LAB_MEM:-$(dirname "${ROOT}")/enterprise-ad-network-lab/scripts/host/lab-mem.py}"

# Start order matters: firewall, DC, storage, then the nodes that depend on them.
declare -A PROFILE=(
  [core]="101 201"
  [cluster]="101 201 311 301 302"
  [backup]="101 201 311 301 302 211 322 321"
  [dr]="101 102 201 202 211 311 322 323 321"
  [off]=""
  # 251/252: the companion repo's emulated network printers (LXC containers, its issue #39).
  [ad-lab]="101 102 201 202 211 251 252 221 231"
  # Every lab VM of both repos: capacity evidence and health checks only, never RTO timings
  # (they would measure the swapping laptop, not the design).
  [full]="101 102 201 202 211 251 252 221 311 301 302 322 323 321 231"
)
# Every VM a profile may touch (both repos), in stop order: the reverse of their dependencies.
# The Hyper-V nodes go one at a time: the first one drains its roles to the second, and when the
# last node stops the cluster shuts its guests down (OfflineAction = Shutdown). Anything else on
# the host is left alone.
LAB_VMS="321 322 323 231 251 252 221 301 302 311 211 202 201 102 101"

die() { echo "error: $*" >&2; exit 1; }
[[ -r "${TOKEN_FILE}" ]] || die "token file ${TOKEN_FILE} not readable"
AUTH="Authorization: PVEAPIToken=$(jq -er '."full-tokenid" + "=" + .value' "${TOKEN_FILE}")"

api() { curl -sfk -H "${AUTH}" -X "$1" "${API}/$2" "${@:3}"; }
# A lab guest is a VM (qemu) or a container (lxc); the API path differs, nothing else does.
kind() {
  local k
  for k in qemu lxc; do api GET "${k}/$1/status/current" >/dev/null 2>&1 && { echo "${k}"; return; }; done
  echo none
}
status() {
  local k
  k=$(kind "$1")
  [[ "${k}" == none ]] && { echo absent; return; }
  api GET "${k}/$1/status/current" 2>/dev/null | jq -r '.data.status // "absent"' || echo absent
}
name() { api GET "$(kind "$1")/$1/config" 2>/dev/null | jq -r '.data.name // .data.hostname // "?"' || echo "?"; }
wait_task() {
  local upid="$1" st
  for _ in $(seq 1 240); do
    st=$(api GET "tasks/$(jq -rn --arg u "${upid}" '$u|@uri')/status" | jq -r '.data.status + " " + (.data.exitstatus // "")')
    [[ "${st}" == stopped* ]] && { [[ "${st}" == "stopped OK" ]] || die "task ${upid}: ${st}"; return; }
    sleep 2
  done
  die "task ${upid} timed out"
}

show() {
  printf '%-6s %-10s %s\n' VMID NAME STATUS
  for id in $(tr " " "\n" <<<"${LAB_VMS}" | sort -n); do
    s=$(status "${id}")
    [[ "${s}" == absent ]] && continue
    printf '%-6s %-10s %s\n' "${id}" "$(name "${id}")" "${s}"
  done
}

target="${1:-}"
[[ "${target}" == status ]] && { show; exit 0; }
names="${!PROFILE[*]}"
[[ -n "${target}" && -n "${PROFILE[${target}]+x}" ]] || die "usage: $(basename "$0") status|${names// /|}"
want=" ${PROFILE[${target}]} "

# A VM takes its wall clock from the host when it starts, and the firewalls' ntpd may not fix a
# large offset (RCA 2026-11-30-forest-clock-drift in the companion repo): start nothing until the
# host's own clock is NTP-synchronised.
[[ "${target}" == off ]] || for _ in $(seq 1 60); do
  [[ "$(timedatectl show -p NTPSynchronized --value)" == yes ]] && break
  sleep 5
done
[[ "${target}" == off || "$(timedatectl show -p NTPSynchronized --value)" == yes ]] || die "host clock not NTP-synchronised after 5 min (chronyc tracking)"

# Memory guardrail: refuse before touching anything. VMs outside LAB_VMS that are running count
# against the budget too, because this script leaves them alone.
if [[ "${target}" != off ]]; then
  [[ -x "${LAB_MEM}" ]] || die "memory guardrail ${LAB_MEM} not found (clone the companion repo next to this one, or set LAB_MEM)"
  echo "--- memory preflight ${target}"
  "${LAB_MEM}" preflight --want "${PROFILE[${target}]}" --managed "${LAB_VMS}" ||
    die "profile ${target} does not fit the host memory budget"
fi

# Stop first, so the RAM is free before the profile's VMs start.
for id in ${LAB_VMS}; do
  [[ "${want}" == *" ${id} "* ]] && continue
  [[ "$(status "${id}")" == running ]] || continue
  echo "stop  ${id} $(name "${id}")"
  wait_task "$(api POST "$(kind "${id}")/${id}/status/shutdown" --data timeout=300 | jq -r .data)"
done
for id in ${PROFILE[${target}]}; do
  case "$(status "${id}")" in
    absent) echo "skip  ${id} (not created yet)" ;;
    running) echo "ok    ${id} $(name "${id}")" ;;
    *) echo "start ${id} $(name "${id}")"; wait_task "$(api POST "$(kind "${id}")/${id}/status/start" | jq -r .data)" ;;
  esac
done
echo "--- profile ${target}"
show
