# DR drill: Ransomware on a share, Veeam server compromised

A Finance folder on hq-fs01 (`D:\Shares\Finance\dr-drill-ransomware`) is encrypted in place, an infected backup is taken, and the attacker, as administrator of the Veeam server, tries to delete the restore points. The hardened repository keeps them immutable; the folder is restored from the last clean point.

- Run: 2026-12-02 01:59 +07 - commit `1f4f916` - `scripts/dr-drill.sh ransomware`
- Result: **13/13 passed** in 740 s
- **RTO: 82 s** - **RPO: 254 s**
- RTO counts from the incident being declared; between the infection and the declaration the attacker had 370 s, including an infected backup. RPO is the age of the clean point at the infection.

## Timeline

| Time | Event |
| --- | --- |
| 1 s | nightly backup: AGENT hq-fs01 (clean) |
| 287 s | INFECTION: files encrypted in place and renamed, ransom note dropped |
| 288 s | next backup runs before anyone notices: AGENT hq-fs01 (infected) |
| 587 s | ATTACK on the backups from hq-bkp01 (attacker is its administrator) |
| 620 s | attacker: Remove-VBRRestorePoint (clean point) -> accepted (no error) |
| 620 s | attacker: Remove-VBRBackup -FromDisk (whole job) -> accepted (no error) |
| 655 s | INCIDENT DECLARED: choose the last clean restore point, wipe the folder, restore |
| 737 s | data verified |
| 740 s | drill folder removed |

## Checks

| | Check | Observed |
| --- | --- | --- |
| ✅ | test data seeded | 40 files in D:\Shares\Finance\dr-drill-ransomware |
| ✅ | clean backup | Success in 269 s, restore point 2026-12-01T18:47:26.0000000Z |
| ✅ | damage confirmed | locked=40: 40 *.locked files, ransom note present, no original file left |
| ✅ | infected backup taken (the encrypted files are in it) | Success in 269 s, restore point 2026-12-01T18:52:17.0000000Z |
| ✅ | Veeam's deletion task refused the immutable files (Task.DeleteBackup log) | Unable to delete 26 immutable backup files; 4 chains 'saved due to Immutability' |
| ✅ | every restore point still in Veeam after the attack | 26/26 restore points |
| ✅ | hq-bkp01 -> repository SSH (22) | closed |
| ✅ | root on the repository: rename / open for writing every restore point file of the job | 25 files: immutable 25, rename refused 25, write refused 25 |
| ✅ | clean point chosen: newest restore point before the infection | 2026-12-01T18:47:26.0000000Z (skipped 1 newer, infected point(s)) |
| ✅ | Veeam file-level restore from the clean point | 40 files written |
| ✅ | every file matches its original SHA-256 | 40/40 |
| ✅ | no encrypted file and no ransom note left | none |
| ✅ | RTO (declared to verified) < 60 min | 82 s |

<!-- dr-summary: {"drill": "ransomware", "title": "Ransomware on a share, Veeam server compromised", "passed": 13, "total": 13, "rto_s": 82, "rpo_s": 254, "run": "2026-12-02"} -->
