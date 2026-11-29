# Role `iscsi_initiator`

The Hyper-V nodes as iSCSI initiators of hq-san01 with MPIO
([ADR-0003](../../../docs/adr/0003-shared-storage-iscsi-lio.md)), applied by `playbooks/storage.yml`.

| Step | How |
| --- | --- |
| MPIO | `Enable-MSDSMAutomaticClaim -BusType iSCSI` (needs a reboot), with the global default policy Round Robin |
| Timers | iSCSI initiator `EnableNOPOut=1` and `LinkDownTime=5`, plus MPIO path verification on. These are registry settings of the initiator adapter and take effect after a reboot |
| Sessions | One portal and one **persistent** session per fabric. Each is bound to the node's own address on that fabric and uses one-way CHAP (user = node name). The initiator's IQN must be the one the target's ACL expects, or the task fails |
| Disks | Prepared once, from the first node: GPT and NTFS, labelled `CSV` and `Witness`, identified by size |
| Verify | Two connections (one per fabric), two persistent logins, one disk per LUN, both paths Active/Optimized under RRWS. Until the cluster exists, the shared disks must be offline on every node but the first |

Proof: `scripts/storage-path-test.sh` writes `docs/storage/path-failover-report.md`. During
verified write-through I/O, each fabric's NIC is unplugged (Proxmox `link_down`) and plugged back.

## Pitfalls found while building it

1. **`RR` shows as `RRWS`.** LIO is an ALUA target, and for ALUA devices the Microsoft DSM offers
   only `FOO RRWS LQD WP LB`. With both paths in one Active/Optimized group, Round Robin With
   Subset uses both paths. The test measured about 570 MiB per fabric in 20 s.
2. **`mpclaim`'s summary table drops disks while a path changes.** It reports *QuerySingle failed
   ... Error 37* and leaves the disk out. The role and the test therefore read the MPIO disks from
   WMI `MPIO_DISK_INFO`, ask `mpclaim -s -d <n>` for each one, and match them to `Get-Disk` by
   serial number (the NAA id is `6001405` + LIO's serial).
3. **MPIO disk numbers are not `Get-Disk` numbers.** A lookup keyed by the disk number also
   failed silently: `Get-Disk`'s `Number` is a UInt32, and a PowerShell hashtable keyed with Int32
   values does not match it.
4. **`IsPersistent` is not the persistent login.** After a pulled path, every session that the
   initiator re-established reported `IsPersistent = False`, while `iscsicli ListPersistentTargets`
   still listed both logins, and both reconnected after a reboot. The role checks the logins.
5. **Failover took 34 s with the defaults.** Windows sees the link go down within 2 s, but the
   initiator keeps the session (TCP still `Established` after 12 s) until its own timers expire.
   `LinkDownTime` 15 → 5 with NOP-Out cut the stall to **24 s**, with zero I/O errors over 8.8 GB.
   It was not tuned further: the remaining time is TCP's own retransmission timeout, which is
   global to the node. The guests in #6 raise their disk timeout instead, which is the usual
   vendor practice for SAN-backed VMs.
6. **Two hosts must not mount one NTFS volume.** The default SAN policy `OfflineShared` keeps the
   shared disks offline on hq-hv02. The verification asserts this until the cluster takes
   ownership.
7. **`New-Object IO.FileStream` with string enum arguments is ambiguous** in Windows PowerShell
   5.1 (*Multiple ambiguous overloads*). The test's writer casts every argument.
8. **Storage cmdlets can block while MPIO re-adds a path.** In one run, the test writer's
   `Remove-PartitionAccessPath` at the end returned only after 43 min. In the same run, the
   restored iSCSI-B path was not back to Active/Optimized within 120 s, even though MPIO logged
   *Added device* 4 s after the cable came back. The writer now goes through the volume's
   `\\?\Volume{GUID}\` path and calls no storage cmdlet while paths change. Every run since has
   passed. The cause of the slow path is not proven, so the test records the raw per-path states
   if it happens again.
