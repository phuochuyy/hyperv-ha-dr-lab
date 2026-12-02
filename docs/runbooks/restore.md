# Runbook: restore from backup

| | |
| --- | --- |
| Backup server | **hq-bkp01** (172.16.20.51, workgroup), Veeam B&R 13 CE. Console on the server itself (RDP), PowerShell 7 with `Import-Module Veeam.Backup.PowerShell` |
| Repository | **hq-bkr01 hardened** (172.16.20.52): restore points immutable for 7 days, 7 points per job, encrypted |
| Jobs | `HV hq-hvc01 guests` (hq-app01, hq-app02, through the cluster), `AGENT hq-dc01` (application-aware), `AGENT hq-fs01`. Daily schedule, so the worst-case RPO is 24 h |
| Rehearsed by | [restore test](../backup/restore-test-report.md) (full VM and file-level restore) and the [DR drills](../dr/README.md) (deleted files, ransomware, failed DC) |
| Verified weekly | [restore verification](../backup/verify-report.md): the latest point of each clustered guest booted isolated, heartbeat and application checked ([ADR-0007](../adr/0007-restore-verification-without-surebackup.md), [history](../backup/verify-history.md)) |

Every restore ends with **verification against something known**, not only a successful job:

- the file hashes, or the user confirming their files;
- the service answering;
- the health checks below.

## Before any restore

1. **Pick the restore point deliberately.** List the points with their times:

   ```powershell
   Get-VBRRestorePoint -Backup (Get-VBRBackup | Where-Object Name -like 'AGENT hq-fs01*') |
       Sort-Object CreationTime | Format-Table CreationTime, Type, Id
   ```

   - **Deletion or corruption:** the newest point from before the damage.
   - **Ransomware:** the newest point from **before the infection began**, not the newest one.
     Find the infection time first: the first encrypted file's timestamp, or the EDR alert.
     Backups taken after it contain the encrypted data.
2. **Record the RPO** you are accepting: the restore point's age at the time of the incident. Tell
   the data owner what will be lost.
3. **For ransomware, contain first.** Isolate the infected machines before restoring onto them.
   Assume the attacker may hold admin rights on hq-bkp01: the restore points survive it (see
   below), but credentials stored there do not.

## Files or folders (Veeam Agent backup: hq-fs01, hq-dc01)

Measured: **55 s** to restore a folder of 24 files to its original location, with NTFS
permissions ([files drill](../dr/files-report.md)).

```powershell
$rp  = Get-VBRRestorePoint -Backup (Get-VBRBackup | Where-Object Name -like 'AGENT hq-fs01*') |
       Where-Object Id -eq '<point id>'
$flr = Start-VBRWindowsFileRestore -RestorePoint $rp -Reason '<ticket>'
Start-VBRWindowsGuestItemRestore -FileRestore $flr -Path 'D:\Shares\IT\<folder>' -RestorePolicy Overwrite
Stop-VBRWindowsFileRestore -FileRestore $flr
```

- `-RestorePolicy Keep` restores next to existing files instead of over them. Use it when the
  user may have newer versions.
- The restore writes the files back **with their permissions**, so access-based enumeration and
  the AGDLP groups apply again. The drill compares each folder's security descriptor.
- **After ransomware:** delete the encrypted folder first, then restore it whole. Check that no
  `*.locked` file and no ransom note is left ([ransomware drill](../dr/ransomware-report.md),
  restored in 67 s).

## Clustered VM (Hyper-V job: hq-app01, hq-app02)

Measured: **121 s** from the start of the restore to the original content verified over SSH
([restore test](../backup/restore-test-report.md)).

```powershell
$rp = Get-VBRRestorePoint -Backup (Get-VBRBackup -Name 'HV hq-hvc01 guests') -Name 'hq-app01' |
      Sort-Object CreationTime | Select-Object -Last 1
Start-VBRHvRestoreVM -RestorePoint $rp -PowerUp -RegisterAsClusterResource -PreserveVmID $true -Reason '<ticket>'
```

Then:

1. Verify the service in the guest.
2. Run `scripts/ansible.sh playbooks/workloads.yml`. Veeam registers the restored VM as a new
   cluster role with default owners, and the playbook puts the preferred owners and
   `OfflineAction` back.
3. Expect the next backup to warn *Cannot use CBT* once. The restored disks are new, so change
   tracking starts over and the whole disk is read. The run after that is clean.

## Domain controller (non-authoritative)

Use this when a DC is **lost** (disk, OS) and another DC survives. Measured: **4 min 42 s** from
the power cut to the DC healthy. Every AD change made after the backup came back by replication
([DC drill](../dr/dc-report.md), [ADR-0005](../adr/0005-restore-a-failed-dc-from-an-agent-backup.md)).

**If the DC is only down but intact, do not restore it.** Start it and let it catch up
([companion repo runbook](https://github.com/phuochuyy/enterprise-ad-network-lab/blob/main/docs/runbooks/dc-failure.md)).

1. **Keep the failed disk, never boot it again.** Detach it in Proxmox: it becomes `unused0`.
   Delete it only once the restored DC is healthy. Once the restored DC has replicated, booting
   the old disk would make two copies of the same DC.
2. **Write the backup image onto a new disk.** Do it with the restore worker hq-san01
   (`restore_worker`), or follow the steps scripted in `tests/dr/dc_restore.py`:
   1. `Publish-VBRBackupDisk -RestorePoint $rp -AllowedIps 172.16.20.41` publishes the disk.
   2. Hot-plug a new 40 GB disk with a serial into hq-san01.
   3. Mount the vPower NFS export read-only (`vers=3,nolock`).
   4. `dd` the `*-flat.vmdk` onto the new disk, then run
      `sfdisk --relocate gpt-bak-std <disk>`.
   5. `Unpublish-VBRBackupDisk`.
   6. Detach the disk, then move it to the DC's VM as `scsi0` (Proxmox *Reassign owner*). Keep
      the original drive options.
3. **First boot is in DSRM.** Veeam's image of a DC carries `safeboot DsRepair`, so AD DS does
   not start. Log on to the console with the **DSRM password**, which is not the domain
   password, then mark the restore and leave DSRM:

   ```powershell
   reg add HKLM\SYSTEM\CurrentControlSet\Services\NTDS\Parameters /v "Database restored from backup" /t REG_DWORD /d 1 /f
   bcdedit /deletevalue '{current}' safeboot
   shutdown /r /t 0
   ```

   Never take it out of DSRM without the flag. It would boot with its old invocationID, and the
   other DC would quarantine it for a **USN rollback** (event 2095).
4. **Verify after the normal boot**, on the restored DC:

   ```powershell
   Get-WinEvent -FilterHashtable @{LogName='Directory Service'; Id=1109} -MaxEvents 1   # new invocationID
   Get-WinEvent -FilterHashtable @{LogName='System'; Id=16654} -MaxEvents 1             # RID pool invalidated
   foreach ($nc in (Get-ADRootDSE).namingContexts) { repadmin /replicate localhost br-dc01 $nc }
   repadmin /showrepl localhost        # no failures; run it on br-dc01 too
   dcdiag /q                           # no output = no failure
   Get-DhcpServerv4Failover | Format-Table Name, State    # Normal
   ```

   An object created after the backup must exist on the restored DC again.
5. **Clean up:**
   - delete the old disk;
   - run a backup of the DC (`AGENT hq-dc01`) to start a fresh chain point;
   - converge with the companion repo's `playbooks/ad.yml` and expect `changed=0`.

**All DCs lost:** this procedure does not apply. That is a forest recovery: restore one DC
from backup, seize the FSMO roles and clean up the metadata, following Microsoft's AD Forest
Recovery guide.

## The backups themselves are under attack

What a compromised hq-bkp01 can and cannot do, as tested in the
[ransomware drill](../dr/ransomware-report.md) and the
[hardened repository report](../backup/hardened-repo-report.md):

| Attacker action | Result |
| --- | --- |
| `Remove-VBRRestorePoint`, `Remove-VBRBackup -FromDisk` | The cmdlets return **without an error**, but Veeam's DeleteBackup task refuses: *Unable to delete N immutable backup files*. Every point remains |
| SSH to hq-bkr01 | Port 22 is closed to hq-bkp01. Only the admin host may connect |
| Root on hq-bkr01 renames or rewrites a backup file | `EPERM`: the files carry the immutable attribute |

So after an attack:

1. **Check that the points are still there.** If an attacker removed the backups from Veeam's
   configuration (not the disk), rescan the repository:
   `Rescan-VBREntity -Entity (Get-VBRBackupRepository -Name 'hq-bkr01 hardened') -Wait`.
2. **Rebuild hq-bkp01 rather than trust it.** Reinstall it with `playbooks/backup.yml`, import
   the repository and the encryption key. The key's password is only in the secrets file. This
   step is not drilled yet.
3. **Rotate the credentials it stored:** `svc-veeam-hv`, `svc-veeam-agent`. On a DC, local
   admin is a Tier 0 credential.

## A restore verification failed

`scripts/restore-verify.sh` (weekly timer, and the release check) boots the latest point of each
clustered guest as `verify-<vm>`, with every NIC disconnected. Its verdict names the stage that
failed:

| Verdict | Meaning | First steps |
| --- | --- | --- |
| *backup health check* not Success | Veeam found bad blocks in the backup files | Read the health check session in the console. Run an **active full** of `HV hq-hvc01 guests`, then verify again. Until then, the last verified point is the restore target |
| *instant recovery: ...* | Veeam could not mount or start the copy | Often memory: the node needs about 1.3 GB free. The message is Veeam's own |
| *no heartbeat within 240 s* | The copy does not boot: boot loader, kernel, or a disk that does not mount | Connect to `verify-<vm>`'s console on the node during a manual run, or restore the point under another name (runbook section above) and boot it. The production guest probably has the same problem at its next reboot: check it now |
| *application check failed: ...* | The copy boots, but its application is down | The detail is the guest's own error. Check the same service on the production guest: it is probably disabled or broken there too, and only still running |
| *NOT isolated* | A copy ran with a connected NIC | Stop at once: `Get-VBRInstantRecovery \| Stop-VBRInstantRecovery`. Check that the guest at the production address is the production VM. This is a test defect, not a backup defect |

Each verdict is in [verify-history.md](../backup/verify-history.md). A point that failed is not
a restore target until a later point passes.
