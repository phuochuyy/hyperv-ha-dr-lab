# ADR-0005: Restoring a failed DC from its Veeam Agent backup

- Status: Accepted
- Date: 2026-11-30

## Context

hq-dc01 is a Proxmox VM, so Veeam backs it up with Veeam Agent (ADR-0004), not as a Hyper-V
guest. The DR drill of issue #9 must prove that the DC can be rebuilt after a total loss: power
cut and system disk gone. It must also prove that the domain does not roll back. hq-dc01 holds
every FSMO role, DNS and DHCP, and br-dc01 keeps accepting changes while hq-dc01 is down.

The drill has to run unattended, like the other tests, and leave the companion repo's lab as it
found it.

| Option | Notes |
| --- | --- |
| Veeam Recovery Media (bare-metal restore) | The vendor's path for a physical server. It boots a WinPE ISO with an interactive wizard, so it cannot be scripted without driving a console. On restore it marks AD as restored |
| Instant Recovery of the agent backup to the Hyper-V cluster | Fully scriptable, but the DC would end up as a nested VM on new virtual hardware with a new NIC and lose its IP configuration. Failing back to Proxmox would need a second restore |
| Veeam's Proxmox VE plug-in ("restore to Proxmox") | Needs Veeam to hold root-equivalent API or SSH credentials for the hypervisor and a worker VM on it. That gives the backup server control of the host it protects |
| **Publish the backup's disk and write it onto a new Proxmox disk** | `Publish-VBRBackupDisk` exposes the disk read-only over vPower NFS to one IP. A Linux worker writes the raw image onto a new disk, and the Proxmox API moves that disk to the VM. Scriptable, same VM hardware, and no new trust between Veeam and the hypervisor |

An image-level restore of a DC is safe only if the DC knows it was restored. Otherwise it reuses
its old invocationID and update sequence numbers. Partners then ignore its new changes, which is
a **USN rollback**, and the DC is quarantined (event 2095).

A DC learns that it was restored in one of two ways. Either way, at boot it resets its
invocationID and discards its RID pool:

- **The VM-GenerationID changes** (Windows Server 2012 and later). The DC compares the ID with
  the one it stored. Proxmox exposes it as `vmgenid`, but **only root@pam may change it**: the
  API refuses an API token with `only root can set 'vmgenid' config`.
- **The database is flagged as restored.** In Microsoft's non-authoritative restore, the DC is
  in Directory Services Restore Mode (DSRM), where AD DS does not run. The restore sets
  `HKLM\SYSTEM\CurrentControlSet\Services\NTDS\Parameters\Database restored from backup` = 1,
  and the DC restarts normally. The DC then logs event 1109 (new invocationID) and 16654 (RID
  pool invalidated), and clears the flag.

Found in the drill: **Veeam's image of a DC boots into DSRM.** The boot configuration of the
published disk carries `safeboot DsRepair`, while the live DC's does not. A restored copy
therefore cannot start AD DS until someone completes the restore. The first attempt flagged the
database offline in the image's registry (ntfs-3g and hivexregedit, as virt-v2v does), and the
DC booted into DSRM all the same. Only the DSRM step was missing.

## Decision

- **Restore path:**
  1. Veeam publishes the restore point's disk with `Publish-VBRBackupDisk -AllowedIps <worker>`.
  2. The Proxmox API hot-plugs a new disk into the **restore worker** hq-san01 (role
     `restore_worker`: NFS client only, rpcbind masked).
  3. The worker writes the image with `dd conv=sparse`, then moves the backup GPT header to the
     disk's end.
  4. The disk is unplugged and reassigned to hq-dc01 as `scsi0`, with the drive options the
     companion repo's Terraform uses.
- **The restore is completed in DSRM, Microsoft's procedure, from the console.** The console is
  the Proxmox guest agent, running as SYSTEM, so no DSRM password has to leave the secrets file.
  The drill:
  1. checks that the first boot is in DSRM and that NTDS is stopped;
  2. sets `Database restored from backup` = 1;
  3. removes safeboot and reboots.
  This makes the image restore non-authoritative without giving the automation root on the
  hypervisor.
- The drill proves the restore was non-authoritative:
  - event 1109 is logged and the invocationID changes;
  - event 16654 is logged, and a new user gets a SID that no other object holds;
  - an object that hq-dc01 itself wrote after the backup comes back to it from br-dc01;
  - there is no event 2095.
- **The failed disk is kept** (as `unused0`) until every check has passed. In DSRM the copy
  cannot replicate. If the drill fails before the restored DC leaves DSRM, the original disk is
  put back automatically. After the normal boot, starting the old disk would create a second copy
  of the same DC, so recovery from that point is manual.
- **Authoritative restore is out of scope.** That is restoring deleted objects over the partner's
  version. In this domain it would be done with the AD Recycle Bin, or `ntdsutil` in DSRM after
  this restore.

## Consequences

- The DC's real RPO for directory data is zero while one DC survives: replication brings back
  what the backup missed. The backup protects against losing every DC, and against corruption
  that has already replicated.
- **RTO:** the restore copies the whole disk image; the drill measures this step separately.
  Veeam's Instant Recovery would start sooner, but on the wrong platform.
- **Terraform:** the restored disk is a new volume (`vm-201-disk-N`) in the slot Terraform
  manages, with the same size and options.
- **With root on the hypervisor**, an operator could also set a new `vmgenid`
  (`qm set 201 --vmgenid 1`). It protects against the same rollback, so the two mechanisms do
  not conflict. The lab's automation deliberately runs without root.
- **RTO** includes one extra boot, the DSRM one.
- **Credentials:** the worker needs no Veeam credentials, and Veeam needs no access to Proxmox.
  The Proxmox API token used by the lab automation does the disk moves.
