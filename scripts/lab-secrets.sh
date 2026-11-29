#!/usr/bin/env bash
# Create this repo's missing secrets in ~/.config/lab/secrets.json (chmod 600), the file shared
# with the companion repo (same domain admin). Idempotent: existing values are never changed.
# Called by scripts/ansible.sh.
#
#   iscsi_chap_secret   one-way CHAP secret of the iSCSI target (hq-san01) for the cluster nodes
#                       (Windows requires 12-16 characters)
#   veeam_repo_password  single-use account on the hardened repository (hq-bkr01): used once by
#                        Veeam to deploy its Data Mover, then locked (ADR-0004)
#   veeam_hv_password    domain service account CORP\svc-veeam-hv: local admin on the Hyper-V
#                        nodes only, used by Veeam to back up the cluster
#   veeam_agent_password  domain service account CORP\svc-veeam-agent: local admin on hq-dc01
#                        and hq-fs01, used by Veeam to deploy and run Veeam Agent
#   veeam_encryption_password  backup job encryption; without it the backups cannot be read
set -euo pipefail

SECRETS_FILE="${SECRETS_FILE:-${HOME}/.config/lab/secrets.json}"
[[ -f "${SECRETS_FILE}" ]] || { echo "error: ${SECRETS_FILE} missing (built by the companion repo)" >&2; exit 1; }

umask 077
tmp="$(mktemp "${SECRETS_FILE}.XXXXXX")"
trap 'rm -f "${tmp}"' EXIT
cp "${SECRETS_FILE}" "${tmp}"

# <length> random characters from [A-Za-z0-9], at least one of each class.
gen() {
  python3 -c '
import secrets, string, sys
a = string.ascii_letters + string.digits
while True:
    p = "".join(secrets.choice(a) for _ in range(int(sys.argv[1])))
    if any(c.islower() for c in p) and any(c.isupper() for c in p) and any(c.isdigit() for c in p):
        print(p); break' "$1"
}

declare -A SECRETS=([iscsi_chap_secret]=16 [veeam_repo_password]=24 [veeam_hv_password]=24 [veeam_encryption_password]=24 [veeam_agent_password]=24)
added=0
for name in "${!SECRETS[@]}"; do
  if ! jq -e --arg n "${name}" '.[$n]' "${tmp}" >/dev/null; then
    jq --arg n "${name}" --arg v "$(gen "${SECRETS[${name}]}")" '.[$n] = $v' "${tmp}" >"${tmp}.new" && mv "${tmp}.new" "${tmp}"
    added=$((added + 1))
  fi
done

if (( added > 0 )); then
  mv "${tmp}" "${SECRETS_FILE}"
  echo "lab-secrets: generated ${added} secret(s) in ${SECRETS_FILE}" >&2
fi
