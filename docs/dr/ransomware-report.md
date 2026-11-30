# DR drill: Ransomware on a share, Veeam server compromised

A Finance folder on hq-fs01 (`D:\Shares\Finance\dr-drill-ransomware`) is encrypted in place, an infected backup is taken, and the attacker, as administrator of the Veeam server, tries to delete the restore points. The hardened repository keeps them immutable; the folder is restored from the last clean point.

- Run: 2026-11-30 15:56 +07 - commit `37fa320` - `scripts/dr-drill.sh ransomware`
- Result: **13/13 passed** in 682 s
- **RTO: 67 s** - **RPO: 255 s**
- RTO counts from the incident being declared; between the infection and the declaration the attacker had 335 s, including an infected backup. RPO is the age of the clean point at the infection.

## Timeline

| Time | Event |
| --- | --- |
| 1 s | nightly backup: AGENT hq-fs01 (clean) |
| 279 s | INFECTION: files encrypted in place and renamed, ransom note dropped |
| 280 s | next backup runs before anyone notices: AGENT hq-fs01 (infected) |
| 566 s | ATTACK on the backups from hq-bkp01 (attacker is its administrator) |
| 589 s | attacker: Remove-VBRRestorePoint (clean point) -> accepted (no error) |
| 589 s | attacker: Remove-VBRBackup -FromDisk (whole job) -> accepted (no error) |
| 613 s | INCIDENT DECLARED: choose the last clean restore point, wipe the folder, restore |
| 679 s | data verified |
| 682 s | drill folder removed |

## Checks

| | Check | Observed |
| --- | --- | --- |
| ✅ | test data seeded | 40 files in D:\Shares\Finance\dr-drill-ransomware |
| ✅ | clean backup | Success in 268 s, restore point 2026-11-30T08:45:45.0000000Z |
| ✅ | damage confirmed | locked=40: 40 *.locked files, ransom note present, no original file left |
| ✅ | infected backup taken (the encrypted files are in it) | Success in 268 s, restore point 2026-11-30T08:50:27.0000000Z |
| ✅ | Veeam's deletion task refused the immutable files (Task.DeleteBackup log) | Unable to delete 10 immutable backup files; 4 chains 'saved due to Immutability' |
| ✅ | every restore point still in Veeam after the attack | 10/10 restore points |
| ✅ | hq-bkp01 -> repository SSH (22) | closed |
| ✅ | root on the repository: rename / open for writing every restore point file of the job | 9 files: immutable 9, rename refused 9, write refused 9 |
| ✅ | clean point chosen: newest restore point before the infection | 2026-11-30T08:45:45.0000000Z (skipped 1 newer, infected point(s)) |
| ✅ | Veeam file-level restore from the clean point | 40 files written |
| ✅ | every file matches its original SHA-256 | 40/40 |
| ✅ | no encrypted file and no ransom note left | none |
| ✅ | RTO (declared to verified) < 60 min | 67 s |

<!-- dr-summary: {"drill": "ransomware", "title": "Ransomware on a share, Veeam server compromised", "passed": 13, "total": 13, "rto_s": 67, "rpo_s": 255, "run": "2026-11-30"} -->
