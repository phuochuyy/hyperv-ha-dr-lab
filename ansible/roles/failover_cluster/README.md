# Role `failover_cluster`

Builds the failover cluster **hq-hvc01** on the Hyper-V nodes (issue #5), applied by
`playbooks/cluster.yml`. The design is in [docs/architecture.md](../../../docs/architecture.md),
"Cluster".

| Step | How |
| --- | --- |
| Validation gate | Before the cluster exists, `Test-Cluster` runs on both nodes (all categories, including storage). Any category other than Success or Warning stops the role. The report stays on hq-hv01 in `C:\Windows\Cluster\Reports\`. `scripts/cluster-report.sh` parses it into `docs/cluster/validation-report.md` |
| Cluster | `New-Cluster` with name hq-hvc01, address 172.16.20.30 and `-NoStorage`. The computer object is created in the nodes' OU |
| Disks | The available disks are added, then named by size: the 50 GB disk becomes **CSV** (a Cluster Shared Volume, mounted at `C:\ClusterStorage\CSV`) and the 1 GB disk becomes **Witness** (the disk witness) |
| Networks | Named by subnet: Mgmt (cluster and client), LiveMigration (cluster only), and iSCSI-A and iSCSI-B (role none, so the cluster never uses the storage fabrics) |
| Live migration | `MigrationExcludeNetworks` on the Virtual Machine resource type excludes every network except LiveMigration |
| Resiliency | `ResiliencyDefaultPeriod` = 30 s (pitfall 5) |
| Hyper-V paths | The default VM and VHD paths on every node point to the CSV |
| Verify | Nodes Up, the IP online and in DNS, quorum with the disk witness, CSV online at its path, every network's name, role and state, the live-migration network, and the VM path. The role runs as `become`; see below |

A second run reports `changed=0`.

## Pitfalls found while building it

1. **Validation found a target bug first.** *Validate SCSI-3 Persistent Reservation* failed, and
   every later storage test was cancelled. The cause was a missing directory on the iSCSI target
   (role `iscsi_target`, pitfall 1). The gate is why it was caught before the cluster existed.
2. **Cluster cmdlets need credentials that can hop.** Reading the cluster from hq-hv02 over WinRM
   (NTLM) failed with *Unknown error*: `-Cluster hq-hvc01` is an RPC call to the node that holds
   the cluster name, which is a second hop. The cluster tasks therefore run with `become`, as the
   domain admin.
3. **Only the owner node sees a disk.** Right after `Add-ClusterDisk`, a disk may belong to the
   other node, and `Get-Disk` there has no size or GPT id for it. The role moves *Available
   Storage* to itself before matching the cluster disks to the LUNs by `DiskIdGuid`.
4. **The quorum type reads `Majority`.** Since Windows Server 2012 R2 (dynamic quorum), a cluster
   with a disk witness reports `QuorumType = Majority`, not `NodeAndDiskMajority`. The witness is
   checked through `QuorumResource`.
5. **A dead node's VMs waited 4 minutes.** After a hard power-off of hq-hv01, the cluster marked
   it Down within 15 s, but its guest came back on hq-hv02 only after 248 s. The cause is VM
   compute resiliency (Windows Server 2016 and later): the cluster cannot tell a crashed node from
   an isolated one, so it leaves the VMs *unmonitored* for `ResiliencyDefaultPeriod`, 240 s by
   default, rather than risk starting a VM that may still be running. The role sets 30 s
   (`cluster_resiliency_period`), which still rides out a short blip on the dedicated cluster
   networks. The guest was Online on the other node 45 s after the power-off.
6. **A node's Mgmt adapter can carry the cluster address.** 172.16.20.30 lives on whichever node
   owns the core cluster group. After the failover it was on hq-hv02, and `hyperv_node`'s check
   "Mgmt has exactly the node address" failed. That check now allows the cluster address.
7. **`-Cluster <name>` returns nothing over WinRM on a non-owner node, with no error.** Without
   the parameter, the cmdlets talk to the local cluster service and work on either node. The
   tests rely on this.
