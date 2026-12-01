# Role `clustered_guests`

Creates the highly available guests on cluster hq-hvc01 (issue #6), applied by
`playbooks/workloads.yml`. It runs on the first node as the domain admin.

| Step | How |
| --- | --- |
| Images | The VHDX and the seed ISOs are downloaded from hq-san01's image server to `C:\ClusterStorage\CSV\Images` when they are missing or a different size |
| VM | Each guest gets its own copy of the VHDX on the CSV and a Generation 2 VM with 1 vCPU and Hyper-V Dynamic Memory (`memory_mb` at boot, `memory_min_mb`-`memory_max_mb` after; Ubuntu's `hv_balloon` reports the demand). Secure Boot uses the **Microsoft UEFI CA** template, because Ubuntu's shim is not signed with the Windows one. The VM gets a static MAC, the seed ISO on a DVD drive, and no automatic checkpoints |
| Cluster | `Add-ClusterVirtualMachineRole`, with preferred owners (its own node first), started, and live-migrated to its preferred node if it is elsewhere. The VM resource's `OfflineAction` is **Shutdown** (2), not the default Save, so `Stop-Cluster` or the last node going down shuts the guest down cleanly instead of leaving it in a saved state |
| Verify | Every guest is Online, on its preferred node, answers ping (waiting up to 4 min for a first boot), and has `OfflineAction` = 2 |

A second run reports `changed=0`. After a node failure, the run live-migrates each guest back to
its preferred node, so the playbook doubles as failback.

Proof: `scripts/cluster-failover-test.sh` writes `docs/cluster/failover-test-report.md`. It runs
live migration under continuous ping, then a hard power-off of a node.

## Dynamic Memory on existing guests

Dynamic Memory can only be switched on while a VM is off, and only on the node that owns it: the
nodes accept WinRM from the admin host only, not from each other. `tasks/memory.yml` therefore
runs on every node, for the guests that node owns. For each one it:

1. stops the role;
2. brings only the **Virtual Machine Configuration** resource back online. While the role is
   offline the node unregisters the VM, so `Get-VM` and `Set-VMMemory` cannot find it;
3. sets the memory;
4. starts the role.

The guest is down for one reboot. `tasks/memory_verify.yml` collects the guests from each node.
It asserts that Dynamic Memory is on within the inventory's bounds, and that every guest reports
a non-zero demand.
