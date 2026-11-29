# Role `hv_guest`

The Hyper-V integration daemons in the clustered Ubuntu guests (hq-app01, hq-app02), applied by
`playbooks/workloads.yml`.

| Step | How |
| --- | --- |
| Packages | `linux-cloud-tools-<running kernel>` and `linux-cloud-tools-common`. Ubuntu builds the daemons per kernel |
| Daemons | `hv-vss-daemon` lets a Hyper-V checkpoint freeze the guest's file systems. `hv-kvp-daemon` reports the guest's addresses to the host |

Why: without `hv_vss_daemon`, Veeam's checkpoints of these guests were **crash consistent**.
With the daemon and the job's *Hyper-V guest quiescence* option, the job log shows
`Creating VM recovery checkpoint (mode: Hyper-V child partition snapshot)`: the guest froze its
file systems for the checkpoint.

## Pitfalls found while building it

1. **The units stay `inactive (dead)` after the install.** They bind to the vmbus device units
   (`BindsTo=sys-devices-virtual-misc-vmbus\x21hv_vss.device`). systemd creates those units only
   after udev has tagged the devices, and that happens at boot.

   Starting a daemon right after the install fails with *A dependency job ... failed*. A handler
   runs `udevadm trigger --subsystem-match=misc --action=add` first.
2. **`linux-cloud-tools-virtual` is the wrong package.** That meta package follows the newest
   kernel (6.8.0-151), not the running one (6.8.0-147). The daemons must match the running
   kernel.
3. **Installing the daemons is not enough.** The Veeam job also needs *Hyper-V guest quiescence*
   (`HvSourceOptions.EnableHvQuiescence`). Without it, Veeam creates a crash-consistent checkpoint
   whenever application-aware processing is off. Role `veeam_server` sets it.
