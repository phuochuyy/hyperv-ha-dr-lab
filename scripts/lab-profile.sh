#!/usr/bin/env bash
# Switch the lab to a RAM profile (docs/architecture.md, "RAM budget"): start the profile's VMs
# in order, shut down (cleanly, through the guest) the lab VMs that are not in it. VMs that do not
# exist yet are skipped. Talks to the Proxmox API with the Terraform token.
#
# Usage: scripts/lab-profile.sh status|off|core|cluster|dr|backup|ad-lab
set -euo pipefail

TOKEN_FILE="${TOKEN_FILE:-${HOME}/.config/pve/terraform-token.json}"
API="https://127.0.0.1:8006/api2/json/nodes/pve"

# Start order matters: firewall, DC, storage, then the nodes that depend on them.
declare -A PROFILE=(
  [core]="101 201"
  [cluster]="101 201 311 301 302"
  [backup]="101 201 311 301 302 211 322 321"
  [dr]="101 102 201 202 211 311 322 321"
  [off]=""
  [ad-lab]="101 102 201 202 211 221 231"
)
# Every VM a profile may touch (both repos), in stop order: the reverse of their dependencies.
# The Hyper-V nodes go one at a time: the first one drains its roles to the second, and when the
# last node stops the cluster shuts its guests down (OfflineAction = Shutdown). Anything else on
# the host is left alone.
LAB_VMS="321 322 231 221 301 302 311 211 202 201 102 101"

die() { echo "error: $*" >&2; exit 1; }
[[ -r "${TOKEN_FILE}" ]] || die "token file ${TOKEN_FILE} not readable"
AUTH="Authorization: PVEAPIToken=$(jq -er '."full-tokenid" + "=" + .value' "${TOKEN_FILE}")"

api() { curl -sfk -H "${AUTH}" -X "$1" "${API}/$2" "${@:3}"; }
status() { api GET "qemu/$1/status/current" 2>/dev/null | jq -r '.data.status // "absent"' || echo absent; }
name() { api GET "qemu/$1/config" 2>/dev/null | jq -r '.data.name // "?"' || echo "?"; }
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

# Stop first, so the RAM is free before the profile's VMs start.
for id in ${LAB_VMS}; do
  [[ "${want}" == *" ${id} "* ]] && continue
  [[ "$(status "${id}")" == running ]] || continue
  echo "stop  ${id} $(name "${id}")"
  wait_task "$(api POST "qemu/${id}/status/shutdown" --data timeout=300 | jq -r .data)"
done
for id in ${PROFILE[${target}]}; do
  case "$(status "${id}")" in
    absent) echo "skip  ${id} (not created yet)" ;;
    running) echo "ok    ${id} $(name "${id}")" ;;
    *) echo "start ${id} $(name "${id}")"; wait_task "$(api POST "qemu/${id}/status/start" | jq -r .data)" ;;
  esac
done
echo "--- profile ${target}"
show
