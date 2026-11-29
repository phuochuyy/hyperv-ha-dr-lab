# Role `hardened_repo`

hq-bkr01 is the Veeam hardened repository ([ADR-0004](../../../docs/adr/0004-backup-veeam-hardened-repository.md)).
`playbooks/backup.yml` applies this role twice: once before the Veeam server is configured and
once after.

| Step | How |
| --- | --- |
| Volume | XFS on the data disk (`scsi1`, by its `/dev/disk/by-id` name) with `reflink=1` and `crc=1`, so synthetic fulls use fast clone. Mounted by label with `nodev,nosuid,noexec`. The role refuses to format a disk that already holds another file system |
| Folder | `/mnt/veeamrepo/backups`, owned by the single-use account, mode 700 (Veeam's requirement) |
| Firewall | nftables, default drop. Veeam Data Mover control (6162) from hq-bkp01 only, data (2500-3300) from the hosts that send backups, SSH from the admin host only. ufw is removed so two managers cannot fight |
| SSH | Keys only, no root, no forwarding, `AllowUsers ansible@<admin host>` |
| Clock | systemd-timesyncd from **hq-fw01**, not a DC. The offset is measured with an SNTP query and must be under 1 s |
| Single-use account | `veeamrepo`: no sudo, a locked password and no SSH, except during the deployment window |
| Verify | `xfs_info`, `findmnt`, folder owner and mode, the nftables chain, `sshd -T -C` for both users, `sudo -l`, `passwd --status`, and the SNTP offset. Every check depends on whether the window is open or closed |

## The deployment window

Veeam deploys its Data Mover over SSH with the [single-use credentials](https://helpcenter.veeam.com/docs/vbr/userguide/hardened_repository.html):
it uses the account once, elevates with sudo, and does not store it.

- **Opening.** The window opens when `hardened_repo_open_window: true` **and** `veeamtransport.service` is not installed yet. During the window the account has:
  - its password (`veeam_repo_password`);
  - sudo through `/etc/sudoers.d/90-veeam-deploy`;
  - SSH with a password from hq-bkp01 only, via a `Match` block, plus a firewall rule for it.
- **Closing.** The second run (`hardened_repo_open_window: false`) closes it again:
  - the sudoers file is removed and the password is locked;
  - `AllowUsers` and the firewall go back to the admin host only.
- **After deployment.** Once the Data Mover is installed, the window never opens again. A compromised Veeam server has no credential that logs on to this host.

The lab keeps key-only SSH from the admin host so Ansible can manage the host. A production hardened repository would also turn that off and use the console.

## Pitfalls found while building it

1. **The repository's clock was 42 min 44 s behind.** On its first sync, timesyncd reported
   `Offset: -42min 44.201346s` against hq-dc01.
   - **Cause:** the whole forest was behind real time, because hq-fw01's ntpd had fallen into orphan mode. See the companion repo's [RCA](https://github.com/phuochuyy/enterprise-ad-network-lab/blob/main/docs/rca/2026-11-30-forest-clock-drift.md).
   - **Why it matters here:** immutability expires against this host's clock.
2. **After the PDC stepped, timesyncd refused it.** The log said *"Server has too large root distance. Disconnecting."*
   - w32time reported a root dispersion of 8.2 s, and timesyncd's limit is 5 s.
   - The repository now syncs from the firewall: stratum 3, and not part of AD.
   - That is also the safer design. Whoever controls AD could move a DC's clock forward and expire the immutable restore points early.
3. **`timedatectl timesync-status` is not a measurement.** It reports the last sample in mixed units (`-42min 44.2s`, `+1.294ms`), and it was stale while timesyncd refused the server. The verify step sends its own SNTP query instead.
4. **An `sshd_config.d` drop-in loses to an earlier file.** sshd keeps the first value it reads for each keyword.
   - The image's `60-cloudimg-settings.conf` sets `PasswordAuthentication no`, so this role's file is `10-hardening.conf`.
   - The `Match` block of the window is placed at the end of that file.
