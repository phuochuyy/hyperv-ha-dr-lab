# Role `clustered_guests`

Creates the highly available guests on cluster hq-hvc01 (issue #6), applied by
`playbooks/workloads.yml`. It runs on the first node as the domain admin.

| Step | How |
| --- | --- |
| Images | The VHDX and the seed ISOs are downloaded from hq-san01's image server to `C:\ClusterStorage\CSV\Images` when they are missing or a different size |
| VM | Each guest gets its own copy of the VHDX on the CSV and a Generation 2 VM with 1 vCPU and static memory. Secure Boot uses the **Microsoft UEFI CA** template, because Ubuntu's shim is not signed with the Windows one. The VM gets a static MAC, the seed ISO on a DVD drive, and no automatic checkpoints |
| Cluster | `Add-ClusterVirtualMachineRole`, with preferred owners (its own node first), started, and live-migrated to its preferred node if it is elsewhere. The VM resource's `OfflineAction` is **Shutdown** (2), not the default Save, so `Stop-Cluster` or the last node going down shuts the guest down cleanly instead of leaving it in a saved state |
| Verify | Every guest is Online, on its preferred node, answers ping (waiting up to 4 min for a first boot), and has `OfflineAction` = 2 |

A second run reports `changed=0`. After a node failure, the run live-migrates each guest back to
its preferred node, so the playbook doubles as failback.

Proof: `scripts/cluster-failover-test.sh` writes `docs/cluster/failover-test-report.md`. It runs
live migration under continuous ping, then a hard power-off of a node.
