# Runbook: Hyper-V node failure

| | |
| --- | --- |
| Service | Cluster **hq-hvc01** (172.16.20.30): nodes hq-hv01 and hq-hv02, the CSV `C:\ClusterStorage\CSV`, the disk witness, and the highly available guests hq-app01 (prefers hv01) and hq-app02 (prefers hv02) |
| Severity | Medium: the guests restart on the surviving node by themselves. High if the second node is at risk too (no redundancy left) or the node does not come back |
| Expected impact | The dead node's guests are **down about 1 min and restart** (a cold boot, not a live migration). The other node's guests are not touched |
| Rehearsed by | `scripts/cluster-failover-test.sh` → [failover-test-report](../cluster/failover-test-report.md): hard power-off of hq-hv01 |

## Symptoms

- Monitoring or users: hq-app01 (or hq-app02) stops answering for about a minute, then answers
  again with a new boot ID.
- On the surviving node:

  ```powershell
  Get-ClusterNode | Format-Table Name, State          # the lost node: Down
  Get-ClusterGroup | Format-Table Name, State, OwnerNode
  Get-WinEvent -LogName System -MaxEvents 20 |
      Where-Object ProviderName -eq 'Microsoft-Windows-FailoverClustering' |
      Format-Table TimeCreated, Id, Message -Wrap      # 1135: node removed from membership
  ```

- On Proxmox: VM 301 or 302 is not running (`qm status 301`), or it runs but does not answer WinRM.

## What happens on its own (measured)

| After the power-off | Event |
| --- | --- |
| 16 s | The cluster marks the node **Down** (event 1135) |
| up to 30 s | The guests stay *unmonitored*: VM compute resiliency waits `ResiliencyDefaultPeriod` = 30 s in case the node is only isolated. The Windows default is 240 s; role `failover_cluster` sets 30 s |
| 44 s | The guest is **Online** on the surviving node |
| 57 s | The guest answers on the network again (the RTO) |

The CSV and the witness stay online: the surviving node takes ownership. The cluster keeps quorum,
because the surviving node and the disk witness hold two of the three votes.

**Do nothing during the first two minutes** except watch. Moving roles by hand during the
resiliency window competes with the cluster.

## Triage (5 min)

1. **Did every guest come back?** If `Get-ClusterGroup` shows a VM role that is not Online after
   2 minutes, start it: `Start-ClusterGroup <name>`. If it fails, read the cluster log for that
   resource (`Get-ClusterLog -Node <survivor> -TimeSpan 15`) before retrying.
2. **Why did the node die?** Look at Proxmox first: was the VM stopped, did it crash, did the host
   run out of RAM? `journalctl -k | grep -i oom`, and the VM's task log. In this lab the host's
   RAM is the usual suspect: see the RAM budget in [architecture.md](../architecture.md).
3. **Is the survivor healthy enough to carry everything?** Check its free memory with
   `Get-Counter '\Memory\Available MBytes'`. Two guests need 2 GB on top of the node's own.

## Recovery

1. **Start the node:** `qm start 301` or `qm start 302`. Wait until WinRM answers. The node rejoins
   the cluster by itself, about 15 s after WinRM is up.
2. **If it stays out:**
   - `Get-ClusterNode` showing `Quarantined` means it was removed from membership 3 times
     within an hour. Windows keeps such a node out for 2 h. On that node, run
     `Start-ClusterNode -ClearQuarantine`.
   - `Paused` means an admin drained it. Run `Resume-ClusterNode <name>`.
3. **Check the storage paths** on the returning node before giving it work. See
   [storage-path-csv-loss.md](storage-path-csv-loss.md), "Verify": both iSCSI sessions are
   connected, and both paths are Active/Optimized.
4. **Fail back** by converging from code: `scripts/ansible.sh playbooks/workloads.yml`. It
   live-migrates each guest back to its preferred node, without downtime: 2-3 s per guest and at
   most 3 pings lost in the test. A second run must report `changed=0`.

## Planned maintenance (not a failure)

To patch or reboot a node, drain it first:
`Suspend-ClusterNode hq-hv01 -Drain -Wait`. Its guests live-migrate, with no outage. Patch and
reboot the node, then run `Resume-ClusterNode hq-hv01 -Failback Immediate`.

A clean shutdown of the node drains it on its own (drain on shutdown). For the whole lab, use
`scripts/lab-profile.sh off`: it stops the nodes one at a time. The last node's guests are shut
down through the integration service (`OfflineAction` = Shutdown), not saved.

## Pitfalls

- **Run the cluster cmdlets without `-Cluster <name>` over WinRM.** From the non-owner node they
  silently return nothing (role `failover_cluster`, pitfall 7).
- **The cluster address moves.** 172.16.20.30 lives on the node that owns the core cluster group,
  so after a failover it is on the other node's Mgmt adapter. That is expected.
- **An unplanned failover is a cold boot.** Applications in the guests must survive a crash, the
  same as on a physical server. Only planned moves are live migrations.
