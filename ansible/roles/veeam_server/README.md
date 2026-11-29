# Role `veeam_server`

hq-bkp01 runs Veeam Backup & Replication 13 Community Edition ([ADR-0004](../../../docs/adr/0004-backup-veeam-hardened-repository.md)).
`playbooks/backup.yml` applies it between the two runs of `hardened_repo`.

| Step | How |
| --- | --- |
| Base | Workgroup, not in the domain. Time from hq-fw01 (`w32tm`, manual peer). Primary DNS suffix `corp.huylab.internal`. Static A and PTR records for hq-bkp01 and hq-bkr01 in AD DNS, written on hq-dc01: neither host can register itself in a secure zone |
| Installation | The owner's ISO is hot-plugged as a SCSI CD-ROM through the Proxmox API. Then `Setup\Silent\Veeam.Silent.Install.exe /AnswerFile ... /SkipNetworkLogonErrors` runs with become, as an async task of about 35 min. Then the ISO is unplugged and the boot order put back. The answer file (`templates/answer.xml.j2`, from the ISO's `VbrAnswerFile_install.xml`) selects Community Edition (`VBR_LICENSE_FILE=0`), bundled PostgreSQL, and no plug-ins for other platforms |
| Service account | `CORP\svc-veeam-hv` in `OU=Service Accounts`, *sensitive and cannot be delegated*. Member of the local Administrators group on the two Hyper-V nodes and nowhere else. Never a Domain Admin |
| Configuration | Veeam's PowerShell module (PowerShell 7). In order: credentials, the cluster hq-hvc01 as a managed server (Veeam deploys its Transport and Hyper-V integration services on both nodes), hq-bkr01 with **single-use credentials** (`Add-VBRLinux -SSHTempCredentials -SSHElevateToRoot`), and the hardened repository (`-Type Hardened -EnableXFSFastClone -EnableBackupImmutability -ImmutabilityPeriod 7`, 2 concurrent tasks). Each step looks first and only adds what is missing |
| Jobs (issue #8) | An encryption key whose password comes from `secrets.json`. Every job goes to the hardened repository with 7 restore points. **`HV hq-hvc01 guests`**: hq-app01 and hq-app02 through the cluster, on-host, RCT/CBT, Hyper-V guest quiescence, daily 22:00, weekly synthetic full. A protection group deploys **Veeam Agent** to hq-dc01 and hq-fs01 with `svc-veeam-agent`. **`AGENT hq-dc01`** and **`AGENT hq-fs01`**: entire computer, VSS with application-aware processing (copy-only), daily 22:30 and 23:00 |
| Verify | Read back from Veeam. Checks: Community licence, the cluster and both hosts, a hardened repository on hq-bkr01 at the designed path, immutability on for 7 days, no stored credentials for the repository host (`CredsId` all zeros), and Veeam's services running on both nodes |

Evidence:

- `scripts/backup-hardening-test.sh` writes [docs/backup/hardened-repo-report.md](../../../docs/backup/hardened-repo-report.md).
- `scripts/backup-restore-test.sh` writes [docs/backup/restore-test-report.md](../../../docs/backup/restore-test-report.md).

## Pitfalls found while building it

1. **Veeam 13 needs PowerShell 7.** The module `Veeam.Backup.PowerShell` loads only in `pwsh.exe`.
   The installer adds PowerShell 7.6.6. The role's tasks use `win_powershell` with `executable:` set to `pwsh`.
2. **The Community Edition licence allows the PowerShell module.** Veeam's licensing page lists only the paid editions.
   - Measured: `Connect-VBRServer` and every cmdlet used here work, and `Get-VBRInstalledLicense` reports `Community`, 10 instances.
   - Exception: `-UsePerVMFile` on `Add-VBRBackupRepository` fails with *This functionality is available in the Enterprise (or higher)*. Per-machine backup files are already the default (`OneBackupFilePerVm: True`).
3. **IDE cannot be hot-plugged.** An ISO set on `ide3` stays a pending change until a power cycle, and Windows never sees it.
   - A SCSI CD-ROM (`scsi5`) appears at once.
   - Proxmox appends a hot-plugged drive to the boot order as a pending change. The role reads the boot order first and writes it back afterwards.
   - Unplugging right after use fails with *still busy in guest* for about 15 s, so the unplug retries.
4. **Jinja is not rendered in YAML mapping keys.** `body: {"{{ veeam_iso_slot }}": ...}` sent the literal key, and the API answered *Parameter verification failed*. The body is now built as one templated dict.
5. **The hardened repository needs TCP 6160 from the Veeam server.**
   - Veeam installs its Installer service over SSH, then talks to it on 6160. The firewall allowed only 6162 and 2500-3300, so `Add-VBRLinux` failed with *Failed to connect to 172.16.20.52:6160: connection timed out*.
   - The nftables drop log on hq-bkr01 showed the SYNs.
6. **A failed Veeam play left the deployment window open.** Ansible ends the playbook when a play has no hosts left, so the play that closes the window never ran.
   - The Veeam play now records a failure in `rescue`.
   - The window is closed.
   - A last play fails the run.
7. **`microsoft.ad.user` manages `userAccountControl` itself.** Setting it again through `attributes` fails with *Custom attribute 'userAccountControl' and extended attribute ... cannot both be specified*. "Not delegated" is set with `Set-ADAccountControl -AccountNotDelegated` instead.
8. **`win_powershell` reports changed unless the script says otherwise.** Every script sets `$Ansible.Changed = $false` first, so that a second run reports `changed=0`.
9. **`Get-VBRProtectionGroup -Name` throws when nothing matches.** It does not return nothing,
   so a "create if missing" check failed with *Protection group ... does not exist*. The role
   filters the full list instead (`Get-VBRProtectionGroup | Where-Object Name -eq ...`), and does
   the same for computer backup jobs.
10. **Agent jobs need `-GeneralTransactionLogAction`.** Application-aware processing for an agent
    job fails with *Specify GeneralTransactionLogAction* unless it is set, even on servers with no
    SQL or Exchange. `PerformCopyOnly` leaves any other backup tool's log chain alone.
11. **The first Hyper-V backups were crash consistent.** The Ubuntu guests had no
    `hv_vss_daemon`, and the job had *Hyper-V guest quiescence* off. Both are fixed: role
    `hv_guest` and `EnableHvQuiescence`. The log now shows *Hyper-V child partition snapshot*.
12. **Agent job sessions are not backup sessions.** `Get-VBRBackupSession` does not list them.
    Use `Get-VBRComputerBackupJobSession`, and for the task logs
    `Get-VBRTaskSession -Session ([Veeam.Backup.Core.CBackupSession]::Get($id))`.
13. **A full VM restore drops the cluster role's preferred owners.** Veeam re-registers the
    restored VM (`-RegisterAsClusterResource`) as a new cluster role with the default owner list.
    The next `playbooks/workloads.yml` run reports `changed` on hq-app01 and sets the owners back
    (hq-hv01, then hq-hv02); the run after that is `changed=0`. Run it after every full VM
    restore.
14. **The first backup after a full VM restore warns *Cannot use CBT*.**
    - The restored VM has new disk files, and Hyper-V's RCT has no change data for them. Veeam
      reads the whole disk once (*There is no change tracking data available associated with
      the specified change tracking identifier*) and the job ends with a Warning.
    - The next run uses CBT again.
    - The restore test accepts this warning, and only this one, after a restore.
