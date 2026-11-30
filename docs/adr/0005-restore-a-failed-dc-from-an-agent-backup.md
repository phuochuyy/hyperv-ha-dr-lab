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

Windows Server 2012 and later solve this with the **VM-GenerationID**. The DC stores the ID it
last saw. If the ID differs at boot, it:

- resets its invocationID;
- discards its RID pool;
- does a non-authoritative SYSVOL sync.

Proxmox exposes the ID as `vmgenid`.

## Decision

- **Restore path:**
  1. Veeam publishes the restore point's disk with `Publish-VBRBackupDisk -AllowedIps <worker>`.
  2. The Proxmox API hot-plugs a new disk into the **restore worker** hq-san01 (role
     `restore_worker`: NFS client only, rpcbind masked).
  3. The worker writes the image with `dd conv=sparse`, then moves the backup GPT header to the
     disk's end.
  4. The disk is unplugged and reassigned to hq-dc01 as `scsi0`, with the drive options the
     companion repo's Terraform uses.
- **A new `vmgenid` on every restore of a DC.** It turns the image restore into a
  non-authoritative restore. The drill proves it:
  - the Generation ID event is logged;
  - the invocationID changes;
  - an object that hq-dc01 itself wrote after the backup comes back to it from br-dc01;
  - there is no event 2095.
- **The failed disk is kept** (as `unused0`) until every check has passed. If the drill fails
  before the restored disk boots, the original disk is put back automatically. After that boot,
  starting the old disk would create a second copy of the same DC, so recovery from that point
  is manual.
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
  manages, and the generation ID changes. The companion repo's plan shows no change, because it
  does not manage `vmgenid`.
- **Credentials:** the worker needs no Veeam credentials, and Veeam needs no access to Proxmox.
  The Proxmox API token used by the lab automation does the disk moves.
