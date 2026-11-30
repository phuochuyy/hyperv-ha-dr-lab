# Runbook: storage path or CSV loss

| | |
| --- | --- |
| Service | Shared storage of cluster hq-hvc01. **hq-san01** (172.16.20.41) is the LIO iSCSI target. It has two independent fabrics, iSCSI-A (VLAN 50, 172.16.50.0/24) and iSCSI-B (VLAN 51, 172.16.51.0/24). Each node has one session per fabric under MPIO (Round Robin With Subset). The LUNs are **CSV** (50 GB, `C:\ClusterStorage\CSV`, holds the guests) and **Witness** (1 GB) |
| Severity | Low for **one path**: I/O continues on the other fabric after a stall of about 24 s. **High for the CSV**: both paths gone, or hq-san01 down, stops every guest |
| Rehearsed by | `scripts/storage-path-test.sh` → [path-failover-report](../storage/path-failover-report.md): each fabric's NIC is unplugged in turn during verified write-through I/O |

## Which case is it?

```powershell
Get-IscsiSession | Format-Table TargetNodeAddress, InitiatorPortalAddress, IsConnected
Get-ClusterSharedVolume | Format-Table Name, State, OwnerNode
Get-ClusterSharedVolumeState | Format-Table Node, StateInfo, FileSystemRedirectedIOReason, BlockRedirectedIOReason
Get-ClusterResource Witness | Format-Table Name, State, OwnerNode
```

| What you see | Case |
| --- | --- |
| One session per node disconnected; CSV Online; `StateInfo` Direct | **A**: one path lost |
| Both sessions of one node down; the CSV is `BlockRedirected` on that node | **B**: one node cut off from storage |
| Both sessions down on both nodes; CSV and Witness failed | **C**: CSV loss (target or both fabrics) |

## A. One path lost

**Impact (measured):** I/O stalls once for about **24 s**, then continues on the other fabric
without errors. The test measured 0 I/O errors and 0 hash mismatches over 8.8 GB. The stall stays
below the guests' 30 s disk timeout.

1. Find the fabric:
   - on the node, `Get-NetAdapter iSCSI-A, iSCSI-B` (adapter down?);
   - on Proxmox, the NIC (`net2` = iSCSI-A, `net3` = iSCSI-B) and any `link_down` flag in
     `qm config 301`;
   - on hq-san01, `ip -br addr` (its fabric interfaces).
2. Fix the link. MPIO re-adds the path on its own, within seconds of the link coming back.
3. **Verify:** both sessions are connected, and both paths are back to Active/Optimized:

   ```powershell
   (Get-CimInstance -Namespace root\wmi -ClassName MPIO_DISK_INFO).DriveInfo | ForEach-Object {
       $n = $_.Name -replace '\D'; mpclaim -s -d $n }      # every path: Active/Optimized
   iscsicli ListPersistentTargets                          # both fabrics listed
   ```

   Do **not** trust `mpclaim -s -d` without a disk number, or `IsPersistent` on a session.
   While a path changes, the summary leaves disks out, and re-established sessions report
   `IsPersistent = False` even though the persistent logins are intact (role `iscsi_initiator`,
   pitfalls 2 and 4).
4. Do not run storage cmdlets in a loop while a path is coming back: they can block for a long
   time (pitfall 8).

## B. One node cut off from storage

The CSV goes into redirected access on that node: its I/O is sent over the cluster network to
the coordinator node. The guests keep running, slowly.

1. Move that node's guests away without downtime:
   `Suspend-ClusterNode <node> -Drain -Wait`.
2. Fix its fabrics as in A, verify, then `Resume-ClusterNode <node> -Failback Immediate`.

## C. CSV loss: hq-san01 down, or both fabrics

**Impact:** every guest stops. The cluster loses the witness, and quorum then rests on the two
node votes.

1. **Do not touch the guests or the cluster yet.** Bring the storage back first:
   - hq-san01 running? Check `qm status 311`. Start it if needed.
   - The target is up? On hq-san01, `sudo targetcli ls`: both portals and both LUNs listed.
   - The ACL entries for both nodes exist? `iscsi_target` applies them from code. Run
     `scripts/ansible.sh playbooks/storage.yml --limit iscsi_targets`.
2. When the sessions are back on both nodes (`Get-IscsiSession`), bring the storage online:
   `Start-ClusterResource Witness`, then `Start-ClusterResource 'CSV'` if it is not online
   already. The guests' roles then start, or start them with `Start-ClusterGroup`.
3. **If the LUN's data is damaged** (the CSV cannot come online, or chkdsk reports corruption),
   the guests are restored from backup to a new LUN: see [restore.md](restore.md), "Clustered
   VM". The CSV is one LUN on one target. This lab has no storage-level replica, a documented
   single point of failure ([ADR-0003](../adr/0003-shared-storage-iscsi-lio.md)).
4. Converge everything from code and expect `changed=0`:
   - `scripts/ansible.sh playbooks/storage.yml`;
   - `scripts/ansible.sh playbooks/cluster.yml`;
   - `scripts/ansible.sh playbooks/workloads.yml`.

## Pitfalls

- **A pulled path looks like nothing happened for a while.** Windows sees the link go down within
  2 s, but the session survives until the initiator's timers expire. The node runs
  `LinkDownTime` 5 with NOP-Out; the defaults gave 34 s.
- **Two hosts must not mount one NTFS volume.** Outside the cluster, never bring the shared disks
  online on hq-hv02 (`Set-Disk -IsOffline $false`). Only the cluster arbitrates them.
