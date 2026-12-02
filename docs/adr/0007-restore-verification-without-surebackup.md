# ADR-0007: Restore verification without SureBackup: isolated Instant Recovery, heartbeat and a KVP application report

- Status: Accepted
- Date: 2026-12-02
- Issue: #26

## Context

The last "0" of 3-2-1-1-0 is *zero errors after recovery verification*. A backup job that ends
in Success only says that the data was written. It does not say that the restore point boots,
or that the application on it starts.

Veeam's tool for this is **SureBackup**:

- it boots restore points in a *virtual lab*, an isolated network behind a proxy appliance;
- it checks heartbeat, ping and application ports or scripts;
- it can also scan content.

The lab runs **Veeam B&R 13 Community Edition**. Measured on 2026-12-02, through Veeam
PowerShell on hq-bkp01:

| Attempt | Result |
| --- | --- |
| `New-VBRHvVirtualLabProxyAppliance` (needed for ping and application tests) | *This functionality is not available in the Community Edition.* |
| `Add-VBRHvSimpleVirtualLab` with no appliance (heartbeat only) | *This functionality is not available in the Community Edition.* |
| `Add-VBRSureBackupContentScanJob` (no virtual lab) | *This functionality requires a valid Enterprise edition license.* |
| `Veeam.Backup.Validator.exe` (CRC of a restore point, command line) | Needs a console: it runs as a scheduled task as SYSTEM, not over WinRM. It reports **every** point of both guests as *"contains corrupted blocks, an active full is required"*, although every reader in its own log returns `BadBlocksCount = 0`. It stops after about 3 s with "Validation was cancelled", the same before and after a new backup and a health check. Veeam's own health check on the same backup ends in Success. Not trustworthy here |
| `Start-VBRBackupHealthCheck` (the job's storage-level corruption guard) | Available; Success |
| `Start-VBRHvInstantRecovery -NICsEnabled $false -PowerUp $true` | Available. The copy runs on a Hyper-V node with its NICs disconnected; heartbeat OK about 13 s after power-on |

## Decision

Build the SureBackup idea from what CE has. `scripts/restore-verify.sh` runs
`tests/backup/verify.py`, which does the following for the latest restore point of each
clustered guest:

1. **Integrity.** Runs `Start-VBRBackupHealthCheck` on the job's backup.
2. **Isolated boot.** Starts Instant VM Recovery as `verify-<vm>`:
   - on the Hyper-V node with the most free memory;
   - powered on, with **every NIC disconnected**.

   That is the isolation a virtual lab would give, without a network: the copy cannot answer at
   the production address or reach anything. The test checks that it really ran disconnected.
3. **Heartbeat.** The Hyper-V Heartbeat integration service must reach OK within 240 s.
4. **Application check, through Hyper-V KVP.**
   - Role `hv_guest` runs a beacon in each guest. Every 15 s it calls its own health page and
     writes `<ok|fail> <epoch> <hostname> <detail>` into the KVP guest pool.
   - The node reads the value over WMI (`Msvm_KvpExchangeComponent.GuestExchangeItems`). No
     network is involved.
   - Only a **fresh** value counts: newer than the start of the recovery, and from the right
     host name. A restored disk carries the last value written before its backup. The spike saw
     that stale "ok" at boot, so a check that only looked for "ok" would pass a dead
     application.
5. **Clean-up.** The instant recovery is stopped and the copy is removed, whatever happened.
6. **History.** Each run appends to `docs/backup/verify-history.md`.
7. **Schedule.** A weekly systemd timer on the admin host (`scripts/systemd/`). It skips the run
   when the `backup` profile is not running. The release check runs it too.

**Detection is proven, not assumed.** `--prove-detection` takes a backup of deliberately bad
guests, without disturbing them while they run:

- on hq-app01, the health page is disabled at the next boot;
- on hq-app02, GRUB's configuration is hidden.

The guests are repaired right after that backup. The verifier must fail both points, each for
the right reason. A fresh backup is then verified as the positive control.

## Consequences

- Restore points are proven to boot and serve, not only written. A broken point is visible
  within a week, or at once with a manual run, long before a real restore needs it.
- The KVP beacon is a small piece of code in every guest, and the application check is only as
  good as the health page it calls. In production, the same pattern would call the real
  service's own health endpoint.
- No ping or network test. The copy has no network by design. An application that only works
  with its dependencies around it (a database, AD) would need an isolated network with those
  dependencies, which is what SureBackup's application groups are for. That needs a paid
  edition, and it is the upgrade path if the licence changes.
- Each verification costs a node about 1.3 GB of memory for a few minutes. The node is chosen by
  free memory, and the run fails clearly if neither node has enough.
- The Validator finding is recorded, not fixed. Veeam's own health check is the integrity
  signal. Validator is not used until its result can be explained.
