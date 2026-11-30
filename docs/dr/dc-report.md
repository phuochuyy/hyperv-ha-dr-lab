# DR drill: Failed domain controller (non-authoritative restore)

hq-dc01 (every FSMO role, DNS, DHCP) loses power and its system disk. It is rebuilt from its Veeam Agent backup onto a new disk through the restore worker, boots into DSRM where the restore is marked, and rejoins the domain non-authoritatively: br-dc01 replicates back everything written since the backup.

- Run: 2026-12-01 02:54 +07 - commit `5d1a7fa` - `scripts/dr-drill.sh dc`
- Result: **21/21 passed** in 852 s
- **RTO: 285 s** - **RPO: 258 s**
- RPO (image) is the restore point's age at the power cut. AD data lost: 0 of 2 objects written after the backup: with a second DC, AD's own replication brings back what the backup missed.
- Restore path: Veeam vPower NFS -> restore worker hq-san01 (dd) -> Proxmox API reassigns the disk; image copy 75 s of the RTO.

## Timeline

| Time | Event |
| --- | --- |
| 4 s | nightly backup: AGENT hq-dc01 |
| 287 s | AD changes after the backup: drill-br-d6012a on br-dc01, drill-hq-d6012a on hq-dc01 |
| 291 s | FAILURE: hq-dc01 power cut, system disk lost (detached, kept as unused0 for rollback) |
| 293 s | restore: Veeam publishes the restore point's disk to the worker (vPower NFS, read-only) |
| 398 s | image written in 75 s, publication removed |
| 405 s | hq-dc01 boots from the restored disk |
| 416 s | hq-dc01 in DSRM: restore marked, safeboot removed, reboot |
| 506 s | hq-dc01 rebooted normally and answers WinRM |
| 571 s | hq-dc01 healthy: replicating, SYSVOL shared, dcdiag clean |
| 574 s | backup after the restore: AGENT hq-dc01 |
| 852 s | old disk local-lvm:vm-201-disk-1 deleted, drill users removed |

## Checks

| | Check | Observed |
| --- | --- | --- |
| ✅ | health gate: replication and DHCP failover healthy, no leftover drill disks | hq-dc01 0 / br-dc01 0 replication failures over 5+5 links; DHCP failover Normal; leftovers none |
| ✅ | backup job 'AGENT hq-dc01' (application-aware) | Success in 266 s, restore point 2026-11-30T19:40:34.0000000Z |
| ✅ | post-backup users exist on both DCs (and are not in the restore point) | drill-br-d6012a, drill-hq-d6012a: hq-dc01 2/2, br-dc01 2/2 |
| ✅ | hq-dc01 has no system disk | old disk local-lvm:vm-201-disk-1 parked as unused0 |
| ✅ | new disk hot-plugged into the restore worker | /dev/disk/by-id/scsi-SQEMU_QEMU_HARDDISK_dr-restore: 42949672960 bytes |
| ✅ | disk published | 172.16.20.51:/VeeamBackup_hq-bkp01.corp.huylab.internal/hq-dc01.corp.huylab.internal_f8249c3550a64388b451329e9bbb892e/80536dba-0c97-428c-a2b9-d69929da20d4.vmdk |
| ✅ | image written to the new disk, GPT valid | 40.0 GiB in 75 s (543 MiB/s), 2 file systems |
| ✅ | new disk attached to hq-dc01 as its system disk | scsi0 local-lvm:vm-201-disk-3 with the original drive options, boot order=scsi0 |
| ✅ | the restored DC boots into DSRM: AD DS cannot start before the restore is marked | bcdedit safeboot = DsRepair, NTDS Stopped |
| ✅ | non-authoritative restore marked in DSRM ('Database restored from backup' = 1), normal boot next | flag 1, safeboot removed |
| ✅ | the DC detected the restore and changed its invocationID (Directory Service event 1109) | 1109: The invocationID attribute for this directory server has been changed. The highest update sequence number at the time the backup was created is as follows: |
| ✅ | invocationID reset (the restored database is a new replication identity) | 55869a5e… -> c836a924… |
| ✅ | RID pool invalidated (event 16654): a new user gets a SID nobody else has | 16654: A pool of account-identifiers (RIDs) has been invalidated. This may occur in the following expected cases:; RID of drill-rid-d6012a 3101 vs drill-hq-d6012a 2602, 1 object with that SID |
| ✅ | AD changes since the backup are back (non-authoritative: replicated in from br-dc01) | drill-br-d6012a (written on br-dc01) and drill-hq-d6012a (written on hq-dc01 itself): 2/2 |
| ✅ | replication has no failures, both directions | hq-dc01 inbound 0 over 5 links, br-dc01 inbound 0 over 5 |
| ✅ | no USN rollback (no event 2095, database writable) | 2095 events: 0, 'Dsa Not Writable': absent |
| ✅ | SYSVOL and NETLOGON shared, SYSVOL ready | shares 2/2, SysvolReady=1, DFSR events none |
| ✅ | dcdiag: Advertising, Replications, FSMO, RID manager, NetLogons, SysVol, Services | all passed |
| ✅ | DHCP failover with br-dc01 back to Normal | Normal |
| ✅ | member server hq-fs01: secure channel against the restored DC | True |
| ✅ | backup job 'AGENT hq-dc01' after the restore (chain continues) | Success in 266 s |

<!-- dr-summary: {"drill": "dc", "title": "Failed domain controller (non-authoritative restore)", "passed": 21, "total": 21, "rto_s": 285, "rpo_s": 258, "run": "2026-12-01"} -->
