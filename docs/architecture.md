# Architecture

A two-node Hyper-V failover cluster, nested on the Proxmox host. It lives in the HQ site of the
companion repo [enterprise-ad-network-lab](https://github.com/phuochuyy/enterprise-ad-network-lab):

- **domain:** `corp.huylab.internal`;
- **DNS and time:** hq-dc01;
- **firewall:** hq-fw01.

Decisions: [ADR-0002](adr/0002-nested-hyper-v-on-proxmox.md) (nested Hyper-V),
[ADR-0003](adr/0003-shared-storage-iscsi-lio.md) (shared storage),
[ADR-0004](adr/0004-backup-veeam-hardened-repository.md) (backup).

## Topology

```mermaid
flowchart TB
  subgraph pve["Proxmox host (vmbr10 = HQ trunk)"]
    subgraph v20["VLAN 20 Servers 172.16.20.0/24 (routed by hq-fw01)"]
      dc["hq-dc01 .11<br/>AD, DNS, time"]
      hv1["hq-hv01 .31"]
      hv2["hq-hv02 .32"]
      clu(["cluster hq-hvc01 .30"])
      san["hq-san01 .41<br/>iSCSI target (LIO)"]
      bkp["hq-bkp01 .51<br/>Veeam B&R CE"]
      bkr["hq-bkr01 .52<br/>hardened repository"]
      g["nested guests .71+<br/>(on the CSV)"]
    end
    subgraph br["Branch site, VLAN 120 172.17.20.0/24 (companion repo, routed by br-fw01)"]
      bro["br-bkr01 .52<br/>off-site hardened repository"]
    end
    v50["VLAN 50 iSCSI A 172.16.50.0/24 - not routed"]
    v51["VLAN 51 iSCSI B 172.16.51.0/24 - not routed"]
    v60["VLAN 60 live migration + cluster 172.16.60.0/24 - not routed"]
  end
  hv1 & hv2 --- v50 & v51 --- san
  hv1 & hv2 --- v60
  hv1 & hv2 -. "external vSwitch (VM NIC)" .- g
  bkp -- "backup traffic" --> bkr
  bkr -- "backup copy over the WireGuard WAN<br/>(150 Mbit/s Veeam, 200 Mbit/s shaper)" --> bro
  bkp -- "Hyper-V integration" --> clu
```

## Hosts

| Host | VMID | Template | vCPU | RAM | Disks | Role |
| --- | --- | --- | --- | --- | --- | --- |
| hq-hv01 | 301 | tpl-ws2022-core (9001) | 2, `cpu: host` | 4 GB | 40 GB | Hyper-V node, cluster member |
| hq-hv02 | 302 | tpl-ws2022-core (9001) | 2, `cpu: host` | 4 GB | 40 GB | Hyper-V node, cluster member |
| hq-san01 | 311 | tpl-ubuntu-2404 (9004) | 1 | 1 GB | 16 GB + 60 GB data | iSCSI target: CSV LUN and witness LUN |
| hq-bkp01 | 321 | tpl-ws2022-desktop (9002) | 4 | 6 GB | 80 GB | Veeam Backup & Replication CE: server, console, proxy (workgroup) |
| hq-bkr01 | 322 | tpl-ubuntu-2404 (9004) | 2 | 1.5 GB | 16 GB + 120 GB data (XFS) | Veeam hardened repository (immutable) |
| br-bkr01 | 323 | tpl-ubuntu-2404 (9004) | 2 | 1.5 GB | 16 GB + 120 GB data (XFS) | Off-site hardened repository at Branch (VLAN 120, 172.17.20.52), the backup copy's target |

Names follow the companion repo's `<site>-<role><nn>` rule, enforced by the `pve-vm` module.
VMIDs are in the `3xx` range reserved for this repo.

## Networks

| VLAN | Name | Subnet | Gateway | Members | Notes |
| --- | --- | --- | --- | --- | --- |
| 20 | Servers | 172.16.20.0/24 | .1 (hq-fw01) | all | Management, domain, Veeam, nested guests |
| 50 | iSCSI A | 172.16.50.0/24 | - | hv01 .31, hv02 .32, san01 .41 | Storage fabric A, MTU 1500, not routed |
| 51 | iSCSI B | 172.16.51.0/24 | - | hv01 .31, hv02 .32, san01 .41 | Storage fabric B, not routed (new: the companion repo reserved 50 and 60) |
| 60 | Live migration | 172.16.60.0/24 | - | hv01 .31, hv02 .32 | Live migration and cluster heartbeat, not routed |

Host addresses end in the same number on every VLAN (hq-hv01 is .31 everywhere), so a capture
or a log line is readable at a glance.

### NICs per Hyper-V node

| # | Proxmox VLAN | Windows name | Address | Use |
| --- | --- | --- | --- | --- |
| 1 | 20 | `Mgmt` | 172.16.20.31/.32, gateway .1, DNS hq-dc01 | Management, domain, cluster client access |
| 2 | 20 | `VM` | none: bound to the external vSwitch `vSwitch-VM` | Nested guests (VLAN 20), `AllowManagementOS = false` |
| 3 | 50 | `iSCSI-A` | 172.16.50.31/.32 | MPIO path 1. Not registered in DNS; cluster role None |
| 4 | 51 | `iSCSI-B` | 172.16.51.31/.32 | MPIO path 2. Not registered in DNS; cluster role None |
| 5 | 60 | `LiveMigration` | 172.16.60.31/.32 | Cluster only; the only live-migration network |

NICs are identified by their **MAC address**, which is fixed in Terraform, and then renamed by
Ansible. Windows' own enumeration order is not stable across clones.

## Storage

- **hq-san01** exports two LUNs with LIO (`targetcli`), through one portal per fabric:
  - **CSV**: 50 GB, holds the nested guests;
  - **Witness**: 1 GB, the cluster's disk witness.
- Every node logs in to both portals. Windows **MPIO** combines the two sessions into one disk per
  LUN. The policy is Round Robin, shown as `RRWS`: LIO is an ALUA target and both paths are
  Active/Optimized. The initiator and MPIO timers are tuned for failover (`iscsi_initiator` README).
- Measured: unplugging a fabric during I/O stalls it for about 24 s, with no error
  ([report](storage/path-failover-report.md)).
- **SCSI-3 persistent reservations** are required by Failover Clustering. LIO supports them,
  and `Test-Cluster` proves it.

## Cluster

- **hq-hvc01** has the name object and the address 172.16.20.30. Its computer account is created
  by the cluster in `OU=Servers,OU=HQ,OU=CORP`.
- **Quorum**: node majority plus the disk witness, so either node survives the loss of the other
  (reported as `Majority` with witness `Witness`: dynamic quorum).
- **Validation**: `Test-Cluster` passes with no failed category ([report](cluster/validation-report.md)).
- **Cluster networks**:
  - Mgmt: cluster and client;
  - LiveMigration: cluster only, and the live-migration network;
  - iSCSI A and iSCSI B: none, so the cluster never uses them.
- **Nested guests**: hq-app01 (.71, prefers hq-hv01) and hq-app02 (.72, prefers hq-hv02). Small
  Ubuntu VMs (512 MB), Generation 2 on the CSV, registered as cluster roles. They are built from
  the official cloud image staged on hq-san01, and their disk timeout is 180 s.
- **Failover**: a node is declared Down after about 15 s (heartbeat 1 s × 20). Its VMs restart on the
  other node once the resiliency period (30 s, not the default 240 s) expires
  ([report](cluster/failover-test-report.md)).

## Backup

- **hq-bkp01** runs Veeam B&R CE. The free edition covers up to 10 workloads, which is enough:
  the nested guests, hq-dc01 and hq-fs01.
- **hq-bkr01** is the hardened repository: Ubuntu with an XFS file system (reflink) and
  **immutability**. Veeam reaches it over SSH with **single-use credentials**: after the first
  connection the account has no sudo and SSH is closed again.
- Restore points stay immutable for the configured period. The ransomware drill shows that a
  compromised backup server cannot delete them.
- **br-bkr01** is the off-site copy (3-2-1-1-0, issue #25): a second hardened repository, built by
  the same role, at the Branch site. A backup copy job in immediate mode sends every new restore
  point of every job there as soon as it exists:
  - *direct* from hq-bkr01's Data Mover to br-bkr01's (ports 2500-3300 only; only the Veeam server
    controls the Data Mover on 6162), still encrypted, with the source's compression and blocks;
  - 7 restore points plus GFS fulls, 4 weekly and 3 monthly: Veeam requires GFS for a copy into an
    immutable repository. The copies stay immutable for 14 days, against 7 at HQ;
  - across the WireGuard WAN: Veeam throttles the flow to 150 Mbit/s with a network traffic rule,
    and br-fw01 shapes it to 200 Mbit/s as the backstop (companion repo). Measured on the first
    copy (20.8 GB of restore points): 157-163 Mbit/s with two tasks, 108 Mbit/s with one task;
    the bottleneck Veeam reports is *Throttling*;
  - one task at a time on br-bkr01: each copy task also runs a Data Mover on hq-bkr01, and with
    two of them hq-bkr01 at its 1 GB ballooning floor lost one to the OOM killer. A WAN-bound copy
    gains nothing from a second task;
  - a copied point is listed by Veeam as soon as its task starts, but it is restorable, and its
    file immutable, only when the copy session ends.
  - Its clock follows br-fw01, and it has its own time-shift budget (issue #29).
- The "HQ repository lost" drill powers hq-bkr01 off hard, attacks the off-site copy from the
  Veeam server, and restores from Branch ([report](dr/offsite-report.md)).

## RAM budget

The host has 23.8 GB of RAM and 8 GB of disk swap, and the lab overcommits on purpose. The rules
are in the companion repo: `docs/host/memory.md` and ADR-0006.

- **Budget.** Guests may use RAM - 2 GB + 50% of disk swap + a zram credit = **27.9 GB**. The zram credit is 4 GB at a 2:1 ratio; 2.8:1 was measured.
- **Floors.** A VM's floor is its ballooning minimum, or all its RAM when ballooning is off.
- **Admission.** `scripts/lab-profile.sh` refuses a profile whose summed floors exceed the
  budget. It checks this before it stops or starts anything (`lab-mem.py preflight`).
- **Run evidence.** `scripts/test-all.sh` records host memory for the whole run. The guardrail
  (peak swap <= 50%, PSI full < 10%) counts as a suite, with the report in
  [`docs/capacity/test-all.md`](capacity/test-all.md).

| VM | RAM | Floor | |
| --- | --- | --- | --- |
| hq-hv01, hq-hv02 | 4096 each | fixed | Nested hypervisors cannot answer a balloon. Their guests use Hyper-V Dynamic Memory instead (256-1024 MB) |
| hq-san01 | 1024 | fixed | iSCSI target of the CSV |
| hq-bkp01 | 6144 | fixed | Veeam commits up to 7.9 GB during jobs. At a 5 GB floor it starved a job for 15 min (zram A/B), so it no longer balloons |
| hq-bkr01, br-bkr01 | 1536 each | 1024 | Transport service only |

Profiles are switched with `scripts/lab-profile.sh <profile>`. It starts the profile's VMs in
order and shuts down the lab VMs that are not in it.

| Profile | VMs | Allocated | Floor |
| --- | --- | --- | --- |
| `core` | hq-fw01, hq-dc01 (companion repo) | 3 GB | 3 GB |
| `cluster` | core + hq-san01, hq-hv01, hq-hv02 | 12 GB | 12 GB |
| `backup` | cluster + hq-fs01, hq-bkp01, hq-bkr01 | 21.5 GB | 20.5 GB |
| `dr` | core + br-fw01, br-dc01, hq-fs01, hq-san01, hq-bkp01, hq-bkr01, br-bkr01: the DR drills and the hardened repository probes, no cluster | 18 GB | 16.5 GB |
| `ad-lab` | the companion repo's whole lab (to run its tests) | 12 GB | 10 GB |
| `full` | every lab VM of both repos: capacity evidence and health checks only, never RTO timings. Measured peak disk swap 30.3% with zram ([capacity/ab-zram.md](capacity/ab-zram.md)), before br-bkr01 was added | 30 GB (1.29x RAM) | 27 GB (budget 27.9 GB) |
| `off` | nothing: every lab VM shut down, in dependency order | 0 | 0 |

VMs are stopped in the reverse of their dependencies: backup, clients, the Hyper-V nodes one at
a time (the first drains its roles to the second; the last one going down shuts the guests down,
see `OfflineAction` in role `clustered_guests`), storage, file server, DCs, firewalls.

The companion repo's Branch site and clients (br-fw01, br-dc01, br-cl01) and hq-lnx01 are
stopped in this repo's profiles. Its domain keeps working on hq-dc01 alone. DHCP failover shows
CommunicationInterrupted until the `ad-lab` profile is started again.

## Admin access path

Automation runs on the Proxmox host (10.10.10.1), the same as in the companion repo. hq-fw01's
WAN rules let the host reach VLAN 20 on SSH, HTTPS, RDP and WinRM HTTPS. The storage and
live-migration VLANs cannot be reached from anywhere but their members.
