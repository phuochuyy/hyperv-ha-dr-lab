# hyperv-ha-dr-lab

A two-node Hyper-V failover cluster with iSCSI shared storage, live migration, Veeam backup to an
immutable repository, and measured disaster-recovery drills - built as code on Proxmox VE, in the
domain of the companion repo [enterprise-ad-network-lab](https://github.com/phuochuyy/enterprise-ad-network-lab).

> Status: 🚧 in progress - see the milestones.

## Design

- [Architecture: hosts, networks, storage, cluster, backup, RAM budget](docs/architecture.md)
- [Architecture Decision Records](docs/adr/)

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
| [Deleted files on a share](docs/dr/files-report.md) | ✅ 8/8 | 55 s (15 min) | 4 min 16 s (24 h) | 2026-11-30 |
| [Ransomware on a share, Veeam server compromised](docs/dr/ransomware-report.md) | ✅ 13/13 | 67 s (1 h) | 4 min 15 s (24 h) | 2026-11-30 |
| [Failed domain controller (non-authoritative restore)](docs/dr/dc-report.md) | ✅ 21/21 | 4 min 42 s (1 h) | 4 min 17 s (AD data 0, image 24 h) | 2026-11-30 |

<!-- dr-table:end -->
