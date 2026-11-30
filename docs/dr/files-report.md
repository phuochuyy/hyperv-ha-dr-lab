# DR drill: Deleted files on a share

A user deletes a project folder (`D:\Shares\IT\dr-drill-project`, 24 files and 3 subfolders, one with its own permissions) from hq-fs01. It is restored from the Veeam Agent backup to its original location with file-level restore; data and NTFS permissions are compared with the state before the deletion.

- Run: 2026-12-01 02:28 +07 - commit `5d1a7fa` - `scripts/dr-drill.sh files`
- Result: **8/8 passed** in 336 s
- **RTO: 54 s** - **RPO: 255 s**
- RPO here is the age of the last restore point when the folder was deleted. With the daily job the worst case is 24 h; Windows Previous Versions on the share would narrow it for this kind of loss.

## Timeline

| Time | Event |
| --- | --- |
| 1 s | nightly backup: AGENT hq-fs01 |
| 278 s | work continues: a file is written after the backup |
| 279 s | FAILURE: folder deleted (D:\Shares\IT\dr-drill-project) |
| 280 s | file-level restore of the folder from the last restore point, original location |
| 334 s | folder verified |
| 336 s | drill folder removed |

## Checks

| | Check | Observed |
| --- | --- | --- |
| ✅ | project folder seeded | 24 files, 4 folders; 'restricted' has protected (non-inherited) permissions |
| ✅ | backup job 'AGENT hq-fs01' | Success in 263 s, restore point 2026-11-30T19:23:34.0000000Z |
| ✅ | damage confirmed | folder absent |
| ✅ | Veeam file-level restore | from restore point 2026-11-30T19:23:34.0000000Z |
| ✅ | every file restored, SHA-256 matches | 24/24 files identical |
| ✅ | NTFS permissions restored (security descriptor of every folder) | 4/4 SDDL identical, 'restricted' still protected |
| ✅ | the file written after the backup is lost (inside the RPO window) | 'written-after-backup.txt' absent - 255 s of work lost |
| ✅ | RTO < 15 min | 54 s |

<!-- dr-summary: {"drill": "files", "title": "Deleted files on a share", "passed": 8, "total": 8, "rto_s": 54, "rpo_s": 255, "run": "2026-12-01"} -->
