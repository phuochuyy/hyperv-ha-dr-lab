# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Added

- `scripts/lab-profile.sh` handles LXC containers as well as VMs. The `ad-lab` and `full` profiles start the companion repo's emulated printers (251 hq-prn01, 252 br-prn01, 128 MB each; enterprise-ad-network-lab #39).
- Automated restore verification (#26, ADR-0007), since Veeam CE has no SureBackup (virtual lab and content scan refused, measured):
  - `scripts/restore-verify.sh`: Veeam's backup health check, then the latest point of each clustered guest booted with Instant VM Recovery as `verify-<vm>` with every NIC disconnected, on the node with the most free memory; Hyper-V heartbeat; the application's own report through Hyper-V KVP, accepted only if newer than the recovery and from the right host; the copy removed in every case;
  - KVP health beacon in role `hv_guest`: the guest checks its health page every 15 s and publishes the result for the host to read, with no network;
  - `--prove-detection`: backs up deliberately bad guests (application disabled at boot; GRUB configuration hidden), repairs them, and requires both points to fail for the right reason before a fresh backup passes;
  - history in `docs/backup/verify-history.md`, a weekly systemd timer (`scripts/systemd/`), the release check's `backup` phase, and a runbook section per verdict.
  - measured: both bad points caught (hq-app01 "Connection refused" from the guest, hq-app02 no heartbeat in 240 s), positive control heartbeat 78-86 s and application 85-92 s after the recovery started, 15/15. The Validator CLI flags every point as corrupted with 0 bad blocks and is not used (ADR-0007).
- Off-site backup copy, 3-2-1-1-0 (#25):
  - br-bkr01 (VMID 323): a second hardened repository at the Branch site, built by role `hardened_repo`, clock from br-fw01, immutable 14 days;
  - backup copy job `COPY off-site br-bkr01`: immediate mode, every job, direct from hq-bkr01's Data Mover, encrypted, 7 points + GFS 4 weekly / 3 monthly (Veeam requires GFS for a copy into an immutable repository). Ansible keeps it enabled;
  - Veeam network traffic rule: 150 Mbit/s to Branch, under the 200 Mbit/s shaper on br-fw01 (companion repo #50);
  - DR drill `dr-drill.sh offsite`, "HQ repository lost": hq-bkr01 powered off hard, the off-site copy attacked from the Veeam server, a folder restored from Branch across the WAN;
  - the hardening test and the time-shift lock tooling cover both repositories; `hardened-repo-time-lock.sh check [REPO]`, `reset REPO ...`;
  - profiles `dr` and `full` include br-bkr01.
  - measured: first copy 20.8 GB, 157-163 Mbit/s (two tasks), 108 Mbit/s (one task); drill 12/12, copy lag 565 s, RTO 90 s.
- `storage-path-test.sh` proves CHAP is enforced: a login with a wrong secret (*Authentication Failure*) and one without CHAP (*Target Error*) are refused. targetcli's "(NOT AUTHENTICATED)" on every session only means no mutual CHAP (backlog #34).
- Hardened repository time-shift lock (#29, ADR-0006):
  - detection: profile switches and the release check stop on `retainLock` and warn at half the 24 h budget; the hardening test fails on it and on any mutable backup file;
  - runbook `docs/runbooks/hardened-repo-time-lock.md`: lab power-off or clock attack, by comparing `moveTime` with the VM's power-off windows (they matched within minutes);
  - `scripts/hardened-repo-time-lock.sh check|reset`: the reset needs `--i-verified-the-cause` and a clock within 1 s of NTP;
  - `maxDeltaValueInSec` stays at the default.
- Cluster-Aware Updating (#24, `docs/cau/`):
  - the CAU clustered role (role `cau`): monthly, pre/post health gates, `MaxFailedNodes 0`, prestaged computer object;
  - `playbooks/cau-run.yml` patches now;
  - `scripts/cau-run.sh` measures a run with ping and HTTP probes on every guest. `--force-drain` rehearses the drain path without updates and is part of the release check.
  - First real run: both nodes 20348.587 -> 20348.2113 in 25 min. It also exposed a 35 s application outage, fixed below.
- Guest health page (`hv_guest`, :8080): hostname and boot id, watched by the availability probes.
- Memory guardrails (#23, companion ADR-0006):
  - `lab-profile.sh` refuses a profile over the host memory budget before touching any VM.
  - New profile `full`, with every lab VM of both repos.
  - `test-all.sh` records host memory, reports it in `docs/capacity/test-all.md` and logs the memory pressure before each suite.
- Ballooning floors: hq-bkp01 5120 MB, hq-bkr01 1024 MB.
- Hyper-V Dynamic Memory for hq-app01 and hq-app02 (256-1024 MB), converted in place on the owning node and verified.
- Capacity reports from the zram A/B in `docs/capacity/`.

### Fixed

- The guests' health page waited for `network-online.target`: a guest booted without a link (a restored copy, isolated) served it only after about 2 min. It now starts after `network.target`, since it binds every address.
- The hardening test's Windows port probe: a refused connection threw inside `Wait()`, and the port kept the previous port's result (2500 showed "open" with nothing listening). Ports are now open, refused or filtered, on Windows and Linux.
- The ransomware drill's root probe matched `*.vi[bk]`: it tested the increments but never the full `.vbk`.
- The off-site repository takes one task at a time: two copy tasks ran two Data Movers on hq-bkr01, which lost one to the OOM killer at its ballooning floor. Role `veeam_server` now applies a changed task limit to an existing repository.
- Dynamic Memory conversion of a role re-created by a Veeam restore. The role came back with OfflineAction = Save, so stopping it saved the VM and `Set-VMMemory` failed with InvalidState.
- hq-bkp01 no longer balloons: at a 5 GB floor, the Veeam server starved a job thread for 15 min.
- `capacity-run.sh` printed an empty start time.

### Changed

- The release check runs the hardened repository probes in the `dr` phase, where both repositories run.
- hq-bkr01: qemu-guest-agent with `guest-exec`, `guest-file-*` and the SSH-key commands blocked. No silent root path for the hypervisor's admins; clean shutdown still works (#29).
- Guests' Dynamic Memory floor 256 -> 512 MB, and `fwupd` masked in the guests: during a CAU drain, hq-app01 ran out of memory at the 256 MB floor and its HTTP service stalled for 35.5 s while ping answered. After the fix, the rehearsal measured a longest HTTP gap of 2.3 s.
- WinRM HTTP 5985 opened between the Hyper-V nodes only, for CAU.
- Ansible and the tests reach domain members as `CORP\Administrator`: Windows LAPS of the companion repo (#33, its ADR-0007) now owns the local Administrator of hq-fs01 and of the Hyper-V nodes. The WORKGROUP backup server keeps its local account; `hyperv_node` uses the template's local account only until the join. Verified by the full release check with LAPS and the CIS member baseline on the nodes: 8/8 suites.
- Companion module `pve-vm` v1.2.0: `started` applies at creation only, so an apply no longer starts VMs a profile stopped.

## [1.0.0] - 2026-12-01

First release. Release check `scripts/test-all.sh`: 8 suites, 0 failed, 83 min (log attached to the release).

### Added

- Repository bootstrap: pre-commit (gitleaks, terraform, yamllint, markdownlint, shellcheck, ansible-lint), CI lint workflow, issue and PR templates
- ADR-0001 (record decisions), ADR-0002 (nested Hyper-V on Proxmox, building on the companion repo)
- Architecture (`docs/architecture.md`): hosts, NICs per node, VLANs 20/50/51/60, storage, cluster, backup, RAM profiles; ADR-0003 (iSCSI on Linux LIO, two fabrics with MPIO), ADR-0004 (Veeam B&R CE with a hardened, immutable repository)
- `scripts/lab-profile.sh`: switch the lab between RAM profiles (core, cluster, backup, ad-lab) through the Proxmox API
- Hyper-V nodes hq-hv01/hq-hv02 (Terraform with the companion module pinned at `modules/pve-vm/v1.1.1`, cpu host, five NICs with fixed MACs) and role `hyperv_node` (adapters named by MAC, storage and live-migration addresses, Hyper-V + Failover Clustering + MPIO, domain join, external VM switch, state verification)
- Shared storage: hq-san01 (Ubuntu, LIO via rtslib, applied as code), LVM-backed LUNs, two fabrics; role `iscsi_initiator` on the nodes (MPIO, persistent CHAP sessions per fabric, failover timers); `scripts/storage-path-test.sh` unplugs each fabric during verified I/O (`docs/storage/path-failover-report.md`)
- `scripts/lab-secrets.sh`: generates this repo's secrets (iSCSI CHAP) into the shared secrets file
- Failover cluster hq-hvc01 (role `failover_cluster`): Test-Cluster gate before creation, CSV and disk witness by size, cluster network names and roles, live migration on VLAN 60 only, Hyper-V paths on the CSV; `scripts/cluster-report.sh` (`docs/cluster/validation-report.md`)
- Clustered workloads: guest images on hq-san01 (role `guest_images`: checksum-verified Ubuntu cloud image to VHDX, NoCloud seeds with a 180 s disk timeout, read-only HTTP on VLAN 20) and highly available Generation 2 guests hq-app01/hq-app02 on the CSV (role `clustered_guests`); `scripts/cluster-failover-test.sh`: live migration under continuous ping and a hard node power-off (`docs/cluster/failover-test-report.md`)
- Cluster: VM compute resiliency period 30 s (default 240 s delayed the failover of a dead node's VMs by 4 min)
- Backup (issue #7): hq-bkp01 and hq-bkr01 (Terraform); role `hardened_repo` (XFS reflink, nftables default drop, SSH from the admin host only, single-use account with a deployment window that always closes, clock from the firewall measured by SNTP); role `veeam_server` (workgroup server, unattended Veeam B&R 13 CE install from the owner's ISO hot-plugged through the Proxmox API, least-privilege `svc-veeam-hv`, cluster hq-hvc01 and an immutable hardened repository as code); `scripts/backup-hardening-test.sh` (`docs/backup/hardened-repo-report.md`)
- `scripts/lab-profile.sh` starts VMs only when the host clock is NTP-synchronised
- Backup jobs (issue #8): encryption key; Hyper-V job for the clustered guests (on-host, RCT/CBT, Hyper-V guest quiescence, weekly synthetic full); Veeam Agent protection group and agent jobs for hq-dc01 (application-aware) and hq-fs01, all to the hardened repository with 7 restore points; least-privilege `svc-veeam-agent` (Tier 0 on the DC, ADR-0004); role `hv_guest` (Hyper-V VSS and KVP daemons in the Linux guests); `scripts/backup-restore-test.sh` (`docs/backup/restore-test-report.md`): full VM restore and file-level restore with verified content and measured RTO
- DR drills (issue #9), `scripts/dr-drill.sh files|ransomware|dc|all`: each causes a real failure, recovers with Veeam, verifies against the state before the failure and measures RTO/RPO. Reports go to `docs/dr/`, and the README table is regenerated from them (`tests/dr/summary.py`):
  - deleted folder: file-level restore; hashes and NTFS security descriptors match;
  - ransomware with a compromised Veeam server: Veeam's deletion task refuses the immutable files, root on the repository cannot rename or write them, and the folder is restored from the last clean point;
  - failed DC: power cut and disk lost; a non-authoritative restore through vPower NFS and a restore worker, completed in DSRM, where the AD database is flagged as restored (ADR-0005)
- Role `restore_worker` (hq-san01): NFS client for Veeam-published disks, rpcbind masked
- DR plan with RTO/RPO targets (`docs/dr/README.md`), ADR-0005
- Runbooks (issue #10): Hyper-V node failure, storage path or CSV loss, restore from backup (files, clustered VM, domain controller, backups under attack)
- `scripts/test-all.sh`, the release check: every test and DR drill in dependency order, switching the RAM profile per phase (`tests/lib/wait_ready.py` waits for services, not just VMs)
- README: what is built, evidence table, operations, rebuild steps

### Fixed

- Node clock guardrail (issue #3) synchronised the nodes to the PDC while the whole forest ran 42 min behind UTC: the host had been suspended and every VM clock froze with it (companion repo RCA 2026-11-30). The backup hosts now follow the firewall's NTP, which follows the host's chrony
- Storage path test: works once the cluster exists, writing through the Cluster Shared Volume instead of the raw volume
- iSCSI target: SCSI-3 persistent reservations failed ("device not ready") because LIO's APTPL directory `pr/` did not exist on Ubuntu
- Shutting the lab down left hq-app02 in a saved state: clustered VM resources now use `OfflineAction` = Shutdown, and `scripts/lab-profile.sh` stops VMs in reverse dependency order, with new profiles `off` and `dr` (issue #19)

[Unreleased]: https://github.com/phuochuyy/hyperv-ha-dr-lab/compare/5afac03aa455a6fa352c2d7433afc3fc017ff8ee...HEAD
[1.0.0]: https://github.com/phuochuyy/hyperv-ha-dr-lab/tree/5afac03aa455a6fa352c2d7433afc3fc017ff8ee
