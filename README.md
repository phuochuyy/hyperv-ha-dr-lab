# hyperv-ha-dr-lab

A two-node Hyper-V failover cluster with iSCSI shared storage and live migration. It is backed up
by Veeam to an immutable repository, and its disaster recovery is measured by drills. It is all
built as code on one Proxmox VE host, in the Active Directory domain of the companion repo
[enterprise-ad-network-lab](https://github.com/phuochuyy/enterprise-ad-network-lab).

Every claim below is backed by an **automated test or drill that runs against the live lab** and
commits its report. There are no screenshots.

## What is built

| Area | What | Code |
| --- | --- | --- |
| Nodes | hq-hv01 and hq-hv02: Windows Server 2022 Core with nested Hyper-V, five NICs each (management, VM, iSCSI A/B, live migration), domain-joined, clocks checked against the PDC | Terraform with the companion module `pve-vm`, role `hyperv_node`, [ADR-0002](docs/adr/0002-nested-hyper-v-on-proxmox.md) |
| Storage | hq-san01: Linux LIO iSCSI target applied as code, CHAP, two independent fabrics, MPIO Round Robin on the nodes with tuned failover timers | roles `iscsi_target`, `iscsi_initiator`, [ADR-0003](docs/adr/0003-shared-storage-iscsi-lio.md) |
| Cluster | hq-hvc01: Test-Cluster gate, Cluster Shared Volume, disk witness, named cluster networks, live migration on its own VLAN, 30 s VM resiliency period | role `failover_cluster` |
| Workloads | Highly available Ubuntu guests on the CSV with preferred owners, clean shutdown when the cluster stops, Hyper-V VSS integration | roles `guest_images`, `clustered_guests`, `hv_guest` |
| Backup | hq-bkp01: Veeam B&R 13 CE, unattended, in a workgroup. hq-bkr01: hardened repository (XFS reflink, immutability, single-use credentials, default-drop firewall). Encrypted jobs for the cluster's guests (Hyper-V) and for hq-dc01 / hq-fs01 (Veeam Agent), least-privilege service accounts. Off-site copy (3-2-1-1-0): an immediate backup copy job to br-bkr01, a second hardened repository at the Branch site, across the WAN, throttled. Restore verification (the last "0"): the latest points are booted isolated every week and must show a heartbeat and a working application | roles `veeam_server`, `hardened_repo`, `hv_guest`, [ADR-0004](docs/adr/0004-backup-veeam-hardened-repository.md), [ADR-0007](docs/adr/0007-restore-verification-without-surebackup.md) |
| Patching | Cluster-Aware Updating in self-updating mode, monthly, one node at a time with drain and failback, health gates before and after each node | role `cau`, [docs/cau](docs/cau/README.md) |
| Recovery | Restore worker for bare-metal style restores of Proxmox VMs from agent backups. Non-authoritative DC restore through DSRM | role `restore_worker`, [ADR-0005](docs/adr/0005-restore-a-failed-dc-from-an-agent-backup.md) |

Design: [architecture, networks, storage, cluster, backup, RAM budget](docs/architecture.md),
[decision records](docs/adr/).

## Evidence

| Test | What it proves | Result | Report |
| --- | --- | --- | --- |
| `scripts/storage-path-test.sh` | CHAP enforced (wrong secret and no CHAP refused); each iSCSI fabric unplugged in turn during verified write-through I/O: no I/O error, failover stall under the guests' disk timeout | 11/11 | [path-failover-report](docs/storage/path-failover-report.md) |
| `scripts/cluster-report.sh` | Test-Cluster validation (the gate before the cluster was created) and the live cluster state | no failed category | [validation-report](docs/cluster/validation-report.md) |
| `scripts/cluster-failover-test.sh` | Live migration of every guest under continuous ping, then a hard power-off of a node: detection, failover, RTO, failback | 20/20 | [failover-test-report](docs/cluster/failover-test-report.md) |
| `scripts/cau-run.sh` | A CAU patch run (or `--force-drain` rehearsal) under ping and HTTP probes on every guest: node results, builds, gates, validation, longest outage, no guest reboot | patch run 11/12, rehearsal after the fix 14/14 | [run-report](docs/cau/run-report.md), [rehearsal-report](docs/cau/rehearsal-report.md) |
| `scripts/backup-hardening-test.sh` | For both hardened repositories (HQ and the off-site copy at Branch): what a compromised Veeam server, another server, the copy's source repository, the admin host and the hypervisor's guest agent can reach; no time-shift lock, every backup file immutable | 37/37 | [hardened-repo-report](docs/backup/hardened-repo-report.md) |
| `scripts/restore-verify.sh [--prove-detection]` | The latest point of each clustered guest boots with every NIC disconnected, reaches a Hyper-V heartbeat, and its application reports OK through KVP; Veeam's health check passes. `--prove-detection`: an unbootable point and a point with the application broken both fail, for the right reason | 7/7; detection 15/15 | [verify-report](docs/backup/verify-report.md), [detection-report](docs/backup/verify-detection-report.md), [history](docs/backup/verify-history.md) |
| `scripts/backup-restore-test.sh` | Known content backed up, destroyed and restored: full VM restore of a clustered guest, file-level restore | 12/12 | [restore-test-report](docs/backup/restore-test-report.md) |
| `scripts/dr-drill.sh files\|ransomware\|offsite\|dc` | The DR drills below | see the table | [docs/dr](docs/dr/) |

`scripts/test-all.sh` is the release check. It runs every test and drill above in dependency
order, switching the RAM profile for each phase, and regenerates the reports. Its log is attached
to each release.

CI runs pre-commit on every push: gitleaks, terraform fmt/validate and tflint, yamllint,
markdownlint, shellcheck, and ansible-lint. Every playbook reports
`changed=0` on a second run.

## Disaster recovery: measured

Every number below comes from a drill run in the lab by `scripts/dr-drill.sh`. The drill causes
the failure, recovers with Veeam and checks the result against the state before the failure. The
table is regenerated from the reports. The targets, the method and the limits are in the
[DR plan](docs/dr/README.md).

- **RTO:** from the failure, or the incident being declared, to the service verified as back.
- **RPO:** the age of the restore point used, when the failure happened.

<!-- dr-table:start -->

| Drill | Result | RTO measured (target) | RPO measured (target) | Run |
| --- | --- | --- | --- | --- |
| [Deleted files on a share](docs/dr/files-report.md) | ✅ 8/8 | 48 s (15 min) | 4 min 15 s (24 h) | 2026-12-02 |
| [Ransomware on a share, Veeam server compromised](docs/dr/ransomware-report.md) | ✅ 13/13 | 82 s (1 h) | 4 min 14 s (24 h) | 2026-12-02 |
| [HQ backup repository lost](docs/dr/offsite-report.md) | ✅ 12/12 | 90 s (1 h) | 13 min 52 s (24 h + copy lag) | 2026-12-02 |
| [Failed domain controller (non-authoritative restore)](docs/dr/dc-report.md) | ✅ 21/21 | 6 min 16 s (1 h) | 4 min 22 s (AD data 0, image 24 h) | 2026-12-02 |

<!-- dr-table:end -->

## Operations

- Runbooks:
  - [Hyper-V node failure](docs/runbooks/node-failure.md);
  - [storage path or CSV loss](docs/runbooks/storage-path-csv-loss.md);
  - [restore from backup](docs/runbooks/restore.md): files, clustered VM, domain controller, and
    what to do when the backups themselves are attacked;
  - [hardened repository time-shift lock](docs/runbooks/hardened-repo-time-lock.md): a lab
    power-off or a clock attack, and the verified reset (`scripts/hardened-repo-time-lock.sh`).

  Each runbook is rehearsed by the test or drill it links.
- [DR plan](docs/dr/README.md): targets, the drills and their limits.
- [Patching the cluster](docs/cau/README.md): `playbooks/cau-run.yml` patches now; CAU does it
  every third Tuesday by itself.
- Each role's README lists the pitfalls found while building it, with the observed evidence.
- The lab's RAM is switched with `scripts/lab-profile.sh off|core|cluster|backup|dr|ad-lab`. It
  stops VMs in reverse dependency order.

## Rebuild from scratch

Prerequisites:

- The companion repo's lab is built: the templates, the domain `corp.huylab.internal`, hq-fw01,
  hq-dc01 and hq-fs01. Its secrets in `~/.config/lab/` are shared with this repo.
- The Proxmox API token in `~/.config/pve/terraform-token.json`.
- The Veeam B&R 13 ISO, downloaded with your own Veeam account, on Proxmox `local` as named in
  `ansible/inventory/group_vars/backup_servers.yml`.
- `terraform` and `ansible-core` (with pywinrm) on the host.

```sh
scripts/tf.sh init && scripts/tf.sh apply            # nodes, hq-san01, hq-bkp01, hq-bkr01
scripts/lab-profile.sh backup                        # or `cluster` until the backup step
for p in nodes storage cluster workloads backup; do scripts/ansible.sh "playbooks/$p.yml"; done
scripts/test-all.sh 2>&1 | tee test-all.log          # the proof, about 85 min
```

## Repository layout

```text
terraform/     lab environment (the VM module comes from the companion repo, pinned by tag)
ansible/       inventory, roles, playbooks
tests/         test and drill runners (Python); tests/lib is shared with the companion repo
scripts/       entry points: tf.sh, ansible.sh, lab-profile.sh, tests, drills, test-all.sh
docs/          architecture, ADRs, runbooks, DR plan, generated reports
```

## License

[MIT](LICENSE)
