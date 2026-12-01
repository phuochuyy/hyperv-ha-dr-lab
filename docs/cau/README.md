# Patching the cluster: Cluster-Aware Updating

The Hyper-V nodes patch themselves, one node at a time, while the guests keep running. Issue #24.

```bash
scripts/ansible.sh playbooks/cau.yml        # the CAU role, its schedule and health gates (idempotent)
scripts/ansible.sh playbooks/cau-run.yml    # patch now
scripts/cau-run.sh                          # patch now, measured -> run-report.md
scripts/cau-run.sh --force-drain            # rehearsal without updates -> rehearsal-report.md
```

Needs the `cluster` profile. The rehearsal is part of the release check (`scripts/test-all.sh`).

## How it works

| Piece | What |
| --- | --- |
| Mode | **Self-updating**: a CAU clustered role (`HQ-HVC01-CAU`) runs the Updating Run from inside the cluster. A remote coordinator would need a domain machine outside the cluster; hq-bkp01 is WORKGROUP on purpose (ADR-0004). |
| Schedule | The third Tuesday of the month: a week after Patch Tuesday, after the standalone servers of the companion repo took the same updates in their rings (its #34). |
| Per node | Pre-update gate, pause and **drain** (live migration of its guests), Windows Update, reboot, resume with **immediate failback**, post-update gate. |
| Gates | `cau-pre-update.ps1` / `cau-post-update.ps1` on every node: every node Up, every guest Online, the CSV online. The post gate records the build. A failed gate stops the run (`MaxFailedNodes 0`): the second node is never patched while the first is sick. |
| AD | The role's computer object is prestaged and handed to the cluster name object. The CNO gets no right to create computers in the OU. |
| Network | WinRM HTTP 5985 between the nodes only (CAU drives each node over WinRM/Kerberos; the templates opened only 5986 to the admin host). |

## Results

| Run | Result | What it showed |
| --- | --- | --- |
| [Patch run](run-report.md), 2026-12-02 | 11/12 | See below. |
| [Rehearsal after the fix](rehearsal-report.md) | 14/14 | Each node drained for 270 s (the install time of the patch run) and rebooted. HTTP gaps were at most **2.3 s** and **1.4 s**, no ping was lost, no guest rebooted, no guest ran out of memory. |

The patch run:

- Both nodes went from 20348.587 to **20348.2113** (CU 2023-11 and .NET 2026-10) in 25 min.
- Each node was drained for about 4.5 min.
- The gates passed and the validation was Success in every category.
- No guest rebooted.
- **But hq-app01's HTTP check failed for 35.5 s while ping kept answering.**

Why the check failed: with both guests on one node, Hyper-V Dynamic Memory squeezed hq-app01
towards its 256 MB floor. The Linux balloon driver reports less demand than the guest needs,
because page cache is not counted. The guest ran out of memory, and the kernel killed `fwupd`.
A ping-only test, like the failover test, would have passed.

The fix (commit `ac00b2a`):

- The guests' Dynamic Memory floor is now 512 MB. With both guests on one node, the nodes keep
  more than 1.4 GB free.
- `fwupd` is masked in the guests: a VM has no firmware to update.

## Pitfalls, measured

- **Trigger with credentials in the session, not `-Credential`.**
  - `Invoke-CauRun` validates every node over PowerShell remoting. From a WinRM/NTLM logon that
    is a double hop: `Test-CauSetup` fails rules 3, 5, 6 and 17 without credentials and passes
    with them.
  - With `-Credential`, CAU starts an internal PowerShell process as that user, which a network
    logon may not do: "Could not initialize internal Windows PowerShell ... Access is denied".
  - So `cau-run.yml` runs with Ansible `become` (runas). `Get-CauReport` and a multi-node
    `Test-Cluster` need the same.
- **A forced run rewrites the role.** After `Invoke-CauRun -ForceSelfUpdate`, the role had a
  RunOnce trigger and its retries were back at the default 3: the monthly schedule was gone.
  Apply `cau.yml` after a forced run. `cau-run.sh` does it and checks it.
- **CAU skips a node with nothing to install**, even with `-ForcePauseDrainAndReboot`: the node
  stayed suspended 0 s, with no reboot. The rehearsal therefore drives the same steps with the
  cluster cmdlets. A CAU run in which a node was not drained fails its check, because nothing
  was measured for that node.
- Validation after a run excludes the Storage category: Storage tests take the CSV offline under
  the running guests.
- Remaining recommendation from `Test-CauSetup`, rule 10: use a machine proxy for Windows
  Update. The lab reaches Windows Update directly through the firewall's NAT.
