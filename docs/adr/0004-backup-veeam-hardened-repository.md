# ADR-0004: Backup with Veeam B&R CE to a hardened, immutable Linux repository

- Status: Accepted
- Date: 2026-11-29

## Context

The target job asks for backup, restore and disaster recovery. A backup is only proven by a
restore, so the restore drills carry the weight here (issues #8 and #9). Ransomware now targets
backups first, so the design must survive a compromised backup server.

The options considered were:

| Option | Notes |
| --- | --- |
| **Veeam Backup & Replication Community Edition** | The de-facto standard for Hyper-V and VMware backup in the job market. Free for up to 10 workloads. Hyper-V cluster aware (CSV, changed block tracking). Supports a **hardened repository** with immutability |
| Windows Server Backup + Hyper-V Replica | Built in and free, but no central management, no immutable copies, and a weak signal on a CV |
| Proxmox Backup Server | Excellent, but it backs up the Proxmox layer, not the Hyper-V workloads this repo is about |

The installer can only be downloaded with the owner's free Veeam account. It is uploaded once to
the Proxmox `local` storage and is never committed.

## Decision

- **hq-bkp01**: Windows Server 2022 with the Desktop Experience (the Veeam console needs it). It
  runs the Veeam server, console and proxy, with its own PostgreSQL configuration database.
  - **Not in the domain:** it stays in a workgroup, and no domain account can log on to it. A
    compromised domain must not take the backup server with it.
  - **Sizing:** 4 vCPU and 6 GB. Veeam 13 documents 16 GB as the minimum; this is a deliberate
    lab deviation (24 GB host, five workloads, one concurrent job). The other platform plug-ins
    and the Entra ID database are not installed, to save memory.
  - **Installation:** unattended, with Veeam's silent installer and an answer file (Community
    Edition: `VBR_LICENSE_FILE=0`). The owner's ISO is hot-plugged through the Proxmox API for the
    installation only.
- **hq-bkr01**: an Ubuntu 24.04 **hardened repository**.
  - **Storage:** the data disk is formatted XFS with `reflink=1`, so synthetic full backups use
    block cloning (fast clone).
  - **Immutability:** restore points are immutable for a set period (lab value 7 days). The
    immutable flag is set on the Linux side, so even a Veeam administrator cannot delete them
    early.
  - **Single-use credentials:** a local user without sudo is used once to deploy the Veeam
    transport service. SSH is then disabled for it.
  - **Clock:** it syncs from the firewall's NTP, not from a domain controller. Immutability
    expires against this clock, and whoever controls AD could otherwise move it forward.
  - **Firewall:** default drop. Veeam's ports are open only from the hosts that use them, and
    SSH only from the admin host.
- **Jobs:** the clustered nested guests (through the cluster, with CBT), hq-dc01
  (application-aware, AD) and hq-fs01 (file-level restore). Each job keeps 7 restore points.
- **Service accounts:** a dedicated domain account for the Hyper-V hosts (`svc-veeam-hv`), with
  local admin on the nodes only, never a Domain Admin, and marked as not delegable. Its password
  comes from `scripts/lab-secrets.sh`.

## Consequences

- Each drill measures RTO and RPO: time to restore, and the age of the restore point.
- The ransomware drill must show three things:
  - deleting the backup files from hq-bkp01 fails;
  - deleting the restore points through Veeam fails while they are immutable;
  - the restore still succeeds.
- The Veeam installer and licence terms belong to the owner. The repo holds only the automation
  and the evidence, never the installer.
- RAM: the `backup` profile (19.5 GB) is used only while working on M2.
