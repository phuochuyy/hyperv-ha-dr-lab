# Walkthrough: the cluster patches itself

About 6 minutes, recorded one window at a time. What it shows: a monthly patch of a Hyper-V
cluster that the guests do not notice, and the evidence that they did not.

| Scene | Where | What to show |
| --- | --- | --- |
| 1. The setup | **Failover Cluster Manager** → hq-hvc01 → *Cluster-Aware Updating* (or `Cluster-Aware Updating` console from the RSAT tools) | *Configure cluster self-updating options*: the third Tuesday, max failed nodes 0, the pre/post update scripts |
| 2. The gates | Proxmox console of **hq-hv01**: `notepad C:\ProgramData\CAU\cau-post-update.ps1` | Every node Up, every guest Online, the CSV online - or the run stops before the next node |
| 3. Before | Proxmox console of hq-hv01: `sconfig` | OS version `20348.587` |
| 4. Patch now | Terminal: `scripts/cau-run.sh` next to **Failover Cluster Manager** → *Roles* | hq-app01 and hq-app02 live-migrate off the node being patched (Owner Node changes), the node shows *Paused*, then *Up*, and the guests fail back |
| 5. The guest's view | Terminal on hq-san01: `watch -n 0.5 curl -s http://172.16.20.71:8080/` | The page keeps answering, with the same boot id throughout |
| 6. Result | CAU console → *Generate report on past Updating Runs* | Per node: Succeeded, the KBs installed, the time the node was drained |
| 7. Proof | GitHub: `docs/cau/run-report.md`, then `docs/cau/rehearsal-report.md` | The first run's 35 s HTTP gap, the root cause in the commit, and the rehearsal after the fix: 2.3 s |

Say in scene 7: "The first run patched fine and the cluster said everything was green. Only the
HTTP probe showed that one application stalled for 35 seconds, because a guest ran out of
memory while both guests shared a node. Monitoring the service, not just the VM, is what found
it."
