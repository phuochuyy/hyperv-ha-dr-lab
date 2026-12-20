# ADR-0002: Nested Hyper-V on Proxmox, built on the companion repo

- Status: Accepted
- Date: 2026-11-29

## Context

The target job asks for VMware/Hyper-V administration, backup, and disaster recovery. The only
hardware is one Proxmox VE 9.3 laptop: 16 threads, 23 GB RAM, one NVMe disk. A Hyper-V failover
cluster needs at least two hosts and shared storage. Windows cannot use Hyper-V unless the CPU's
virtualization extensions reach the guest.

The companion repo `enterprise-ad-network-lab` (v1.0.0) already provides everything a cluster
needs around it:

- the domain `corp.huylab.internal`, with DNS and time;
- the HQ network, including the VLANs reserved for this repo: **50 Storage** and **60 Live
  migration**, both not routed;
- the golden templates, and the tested Terraform module `pve-vm`.

## Spike (2026-11-29)

A clone of `tpl-ws2022-core` with `cpu: host`, 2 vCPU and 4 GB RAM was tested:

- Windows reported `VirtualizationFirmwareEnabled`, SLAT and VM monitor mode extensions all
  `True`.
- `Install-WindowsFeature Hyper-V` succeeded. After one reboot, `vmms` was running with
  `hypervisorlaunchtype Auto`.
- A nested Generation 2 VM started (`State Running`, CPU in use). Its only warning was "failed
  to boot an operating system", because it had no disk.

The host has `kvm_intel nested=Y`. The spike VM was destroyed afterwards.

## Decision

- Run the Hyper-V nodes as **nested VMs**: Windows Server 2022 **Core** (template 9001) with
  `cpu: host`.
- **Reuse, do not duplicate.** The nodes join the existing domain. The VMs come from the
  companion repo's module, pinned to a commit (module version 1.1.1), and from its templates.
  This repo never changes the companion repo's VMs.
- Identifiers come from the ranges reserved in the companion repo's architecture: VMIDs `3xx`,
  VLANs 50/60 on the HQ trunk `vmbr10`.
- **RAM profiles** instead of running everything at once. While this repo is worked on, the
  companion repo's Branch site and clients are stopped, so only `hq-fw01` and `hq-dc01` are
  needed from it.

## Consequences

- One physical host is a single point of failure for the "cluster". The lab proves the Windows
  side (clustering, CSV, live migration, failover, backup, restore), not hardware redundancy.
  The README says so.
- Nested guests run slower than bare metal. The tests measure behaviour (packet loss during
  live migration, restart time after a node failure), not throughput.
- Hyper-V needs MAC address spoofing for nested guests on an external vSwitch. The Proxmox
  bridge does not filter MACs, so nothing needs to change on the host.
