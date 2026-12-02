# DR drill: HQ backup repository lost

The primary repository hq-bkr01 is powered off hard, as if its disks had failed; a project folder (`D:\Shares\IT\dr-drill-offsite`, 30 files) is deleted from hq-fs01, and the attacker who owns the Veeam server tries to delete the off-site copy too. The folder is restored from the copy at Branch (br-bkr01, immutable), read across the WAN.

- Run: 2026-12-02 17:26 +07 - commit `7f8f07a (dirty - uncommitted changes)` - `scripts/dr-drill.sh offsite`
- Result: **12/12 passed** in 971 s
- **RTO: 128 s** - **RPO: 793 s**
- Copy lag: the restore point reached Branch 524 s after it was written. Until then, losing HQ loses it too: the off-site RPO is the backup interval plus that lag.
- The restore reads the backup across the WireGuard WAN, shaped to 200 Mbit/s by br-fw01 and throttled to 150 Mbit/s by Veeam's traffic rule (companion repo #50, this repo's backup_servers vars).

## Timeline

| Time | Event |
| --- | --- |
| 2 s | nightly backup: AGENT hq-fs01 -> hq-bkr01 |
| 279 s | backup copy job 'COPY off-site br-bkr01' (immediate mode) sends the point to br-bkr01 |
| 811 s | copy complete at Branch (524 s after the backup) |
| 814 s | work continues: a file is written after the backup |
| 819 s | FAILURE: hq-bkr01 powered off hard (primary repository lost), folder deleted (D:\Shares\IT\dr-drill-offsite) |
| 829 s | ATTACK on the off-site copy from hq-bkp01 (attacker is its administrator) |
| 863 s | attacker: copy job 'COPY off-site br-bkr01' disabled and stopped (Stopped) |
| 863 s | attacker: Remove-VBRRestorePoint (off-site copy of P) -> accepted (no error) |
| 863 s | attacker: Remove-VBRBackup -FromDisk (the whole off-site backup) -> accepted (no error) |
| 878 s | INCIDENT RESPONSE: restore the folder from the off-site copy on br-bkr01 |
| 947 s | folder verified |
| 962 s | hq-bkr01 started again (SSH after 13 s) |
| 970 s | copy job enabled again (True) |
| 970 s | drill folder removed |

## Checks

| | Check | Observed |
| --- | --- | --- |
| ✅ | project folder seeded | 30 files in D:\Shares\IT\dr-drill-offsite |
| ✅ | backup job 'AGENT hq-fs01' | Success in 269 s, restore point 2026-12-02T10:10:33.0000000Z |
| ✅ | restore point copied to br-bkr01: copy session Success (copy lag < 30 min) | copy session Success after 524 s (1 task(s)), point at Branch: True |
| ✅ | damage confirmed | folder absent; hq-bkr01 VM stopped, its Data Mover (6162) closed from hq-bkp01 |
| ✅ | Veeam's deletion task refused the immutable off-site files (Task.DeleteBackup log) | Unable to delete 3 immutable backup files; 9 chains 'saved due to Immutability' |
| ✅ | the off-site copy of P still in Veeam after the attack | 3/3 off-site points of hq-fs01 |
| ✅ | root on br-bkr01: rename / open for writing every hq-fs01 backup file of the copy | 3 files: immutable 3, rename refused 3, write refused 3 |
| ✅ | Veeam file-level restore from the off-site copy | restore point in 'br-bkr01 off-site', 30 files written |
| ✅ | every file matches its original SHA-256 | 30/30 |
| ✅ | the file written after the backup is lost (inside the RPO window) | 'written-after-backup.txt' absent - 793 s of work lost |
| ✅ | RTO < 60 min | 128 s |
| ✅ | hq-bkr01 back without a time-shift lock, every backup file immutable | retainLock absent, 0 mutable of 81; the power cut spent 372 s of its budget (81% used) |

<!-- dr-summary: {"drill": "offsite", "title": "HQ backup repository lost", "passed": 12, "total": 12, "rto_s": 128, "rpo_s": 793, "run": "2026-12-02"} -->
