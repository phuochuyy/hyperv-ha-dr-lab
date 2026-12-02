# Disaster recovery drills

A backup is only proven by a restore, and a DR plan only by a drill. Each drill here causes a
real failure in the lab, recovers with the tools an operator would use, checks the result
against the state before the failure, and measures:

- **RTO** (recovery time): from the failure, or the incident being declared, to the service
  *verified* as back. A restore job finishing does not count.
- **RPO** (data loss): the age of the restore point used, at the moment of the failure. Each
  drill also writes data after the backup and shows what is lost and what comes back.

Results: the table in the [README](../../README.md#disaster-recovery-measured), regenerated
from the reports here by `scripts/dr-drill.sh`.

## Targets

| Service | Failure | RTO target | RPO target | How it is met |
| --- | --- | --- | --- | --- |
| File shares | Files or folders deleted | 15 min | 24 h | Veeam Agent backup of hq-fs01 (daily), file-level restore to the original location with NTFS permissions |
| File shares | Ransomware, backup server compromised | 1 h | 24 h | Hardened repository: restore points immutable for 7 days, even for Veeam's administrator. Restore from the last clean point |
| Backups | The HQ repository lost (hardware, site), the off-site copy attacked | 1 h for the data needed first | 24 h + copy lag | Backup copy job in immediate mode to br-bkr01 at Branch, a second hardened repository (immutable 14 days); restore from it across the WAN |
| Active Directory | A DC lost (hardware, disk) | 1 h | 0 for directory data | Veeam Agent backup of each DC (application-aware). Non-authoritative restore: the image boots into DSRM, where the database is flagged as restored ([ADR-0005](../adr/0005-restore-a-failed-dc-from-an-agent-backup.md)); replication from the surviving DC fills the gap |
| Clustered VMs | A Hyper-V node lost | 5 min | 0 | Failover cluster ([failover test](../cluster/failover-test-report.md)) |
| Clustered VMs | A VM corrupted | 30 min | 24 h | Veeam full VM restore ([restore test](../backup/restore-test-report.md)) |

Every target assumes that the restore point works. The restore points of the clustered guests are
verified every week by booting them isolated ([restore verification](../backup/verify-report.md),
[ADR-0007](../adr/0007-restore-verification-without-surebackup.md)).

The targets are lab values for a small office. In production they come from a business impact
analysis, and a 24 h RPO for file shares would usually be tightened, with more frequent jobs or
Previous Versions.

## Drills

| Drill | Command | Failure caused | Recovery | Proves |
| --- | --- | --- | --- | --- |
| [Deleted files](files-report.md) | `scripts/dr-drill.sh files` | A project folder (24 files, 3 subfolders, one with its own permissions) deleted from the IT share | Veeam file-level restore to the original location | Hashes and the security descriptor of every folder match; a file written after the backup is lost (the RPO window) |
| [Ransomware](ransomware-report.md) | `scripts/dr-drill.sh ransomware` | 40 Finance files encrypted in place, an infected backup taken. The attacker, as admin of hq-bkp01, deletes the restore points and probes the repository | Clean point chosen by time, folder wiped and restored | Veeam's own deletion task refuses the immutable files. Root on the repository cannot rename or write them. All 40 hashes match, no encrypted file left |
| [HQ repository lost](offsite-report.md) | `scripts/dr-drill.sh offsite` | hq-bkr01 powered off hard; a project folder (30 files) deleted from hq-fs01; the attacker, as admin of hq-bkp01, deletes the off-site copy of the restore point and the whole off-site backup | File-level restore from the copy on br-bkr01, read across the WAN | The point reached Branch (copy lag measured); Veeam's deletion task and root on br-bkr01 both refused; hashes match; hq-bkr01 comes back without a time-shift lock |
| [Failed DC](dc-report.md) | `scripts/dr-drill.sh dc` | hq-dc01 (all FSMO roles, DNS, DHCP) hard power-off, system disk detached | Veeam publishes the disk image; the restore worker writes it onto a new disk; the disk is moved to the VM; first boot in DSRM, where the restore is marked, then a normal boot | Event 1109 and a new invocationID, RID pool invalidated (16654, unique SID for a new user), post-backup objects replicated back (including one hq-dc01 wrote itself), no USN rollback, SYSVOL shared, dcdiag clean, DHCP failover Normal, member secure channel |

## Running

1. `scripts/lab-profile.sh dr`. This starts both sites' DCs and firewalls, hq-fs01, the restore
   worker hq-san01, the backup server and both repositories. The cluster stays off, which saves 8 GB.
2. `scripts/dr-drill.sh files|ransomware|offsite|dc|all`. Each drill writes `docs/dr/<drill>-report.md`
   and updates the table in the README. `scripts/dr-drill.sh summary` only rebuilds the table.

Expect about 6 min for `files`, 12 min for `ransomware` and 15 min for `dc`. They are
destructive for their own data only:

- `files`, `ransomware` and `offsite` work in their own folders and delete them at the end;
- `offsite` powers hq-bkr01 off hard and always starts it again, even when a check fails. The
  power cut spends part of hq-bkr01's time-shift budget (issue #29); the report shows how much;
- `dc` replaces hq-dc01's system disk. The old disk is kept as `unused0` until every check has
  passed. If the drill fails before the restored disk boots, the old disk is put back
  automatically.

## Limits

- **One surviving DC.** The DC drill assumes br-dc01 survives. Losing every DC is a forest
  recovery: restore one DC per domain from backup and seize the roles, following Microsoft's
  AD Forest Recovery guide. That case is not drilled here.
- **Root on the repository** could clear the immutable attribute. That is why no path leads to
  root there. The [hardened repository report](../backup/hardened-repo-report.md) proves it:
  SSH only from the admin host, and the Veeam server has no SSH.
- **The off-site copy is one WAN away, not one provider away.** br-bkr01 is a second hardened
  repository at Branch: another site, another firewall, but the same Veeam server, the same
  encryption key and, in the lab, the same physical host. A copy to object storage with object
  lock (or tape) would add a different medium and an account the Veeam server cannot reach.
  If hq-bkp01 is lost too, the copies are imported into a new Veeam server from br-bkr01 with the
  encryption password.
