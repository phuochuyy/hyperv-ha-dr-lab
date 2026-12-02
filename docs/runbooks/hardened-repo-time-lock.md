# Runbook: hardened repository time-shift lock

Issue #29, ADR-0006. Tool: `scripts/hardened-repo-time-lock.sh check [REPO] | reset REPO`.

It applies to both hardened repositories, each with its own budget: hq-bkr01 (VM 322, clock from
hq-fw01) and the off-site br-bkr01 (VM 323, clock from br-fw01, #25). The text below uses
hq-bkr01; for br-bkr01 read its VM and firewall instead.

## Why the lock exists

Immutability on hq-bkr01 means "this backup file cannot be deleted before date X", and X is
judged by the repository's own clock. Moving that clock forward is the classic way to expire
the immutability early and then delete the backups.

Veeam's immutability service therefore sums every forward clock jump it sees into `moveTime`
(`/etc/veeam/immureposvc/timeLog`). Above `maxDeltaValueInSec`, 86400 s by default, it creates
`retainLock` and refuses every immutability change until a human looks (Veeam KB4482).

**A powered-off VM looks exactly like that.** When hq-bkr01 starts after hours off, its clock
leaps forward by the whole off time. The lab's RAM profiles switch it off for hours at a time, so
the 24 h budget gets spent. Measured on 2026-12-02: `moveTime` 32,735 s against 9.1 h of
power-off since the last reset.

## Detection

| Signal | Where |
| --- | --- |
| A profile switch stops with `NOT READY: <repo> time-shift lock` | `tests/lib/wait_ready.py` (backup, dr and full profiles, each repository the profile runs; also `test-all.sh`) |
| A warning once half the budget is used | The same check |
| `no time-shift lock` / `time-shift budget below 90%` / `every backup file immutable` fail | `scripts/backup-hardening-test.sh` |
| Veeam jobs to `hq-bkr01 hardened` (or the copy job to `br-bkr01 off-site`) end with *"A problem occurred during setting the immutable flag: repository time shift detected"* | Veeam console, job history |

The jobs only **warn**. New backups are still written but stay **mutable**, which is the dangerous
part: the 3-2-1-1-0 promise is broken without a failed job.

## Response

1. **Stop writing new backups there and look; do not reset yet.**

   ```bash
   scripts/hardened-repo-time-lock.sh check            # every running repository, or: check hq-bkr01
   ```

   It prints the lock, `moveTime`, how many backup files are mutable, the clock offset to
   hq-fw01, and every power-off window of VM 322 from the Proxmox task log.

2. **Explain `moveTime`.**
   - **Lab power-off**: the power-off windows since the last reset add up to about `moveTime`
     (within a few minutes). Each window matches a profile switch you know about.
   - **Clock attack**: `moveTime` is much larger than the windows explain, or a jump happened
     while the VM was running. Treat hq-bkr01 as compromised. Keep the lock, keep the VM
     isolated, and restore from the other copies (Branch copy, #25). Do not reset.
3. **Verify the clock.** `check` shows the offset to hq-fw01, whose NTP follows the host's
   chrony. It must be under 1 s. If not, fix time sync first (role `hardened_repo`,
   `timesync.yml`).
4. **Reset**, only after steps 2 and 3:

   ```bash
   scripts/hardened-repo-time-lock.sh reset hq-bkr01 --i-verified-the-cause
   ```

   It refuses without the flag, and refuses while the clock is off by 1 s or more. It removes
   `retainLock` (`chattr -i` + `rm`) and restarts `veeamtransport`, as KB4482 describes, then
   shows the state again.
5. **Repair the mutable backups.** Files written during the lock stay mutable. Run an active full
   of each affected job so that a new immutable chain exists, then let retention age out the
   mutable files. Check with `scripts/backup-hardening-test.sh`: *every backup file immutable*.

## Prevention

- Keep hq-bkr01 running while lab work allows it; the profiles that need RAM switch it off.
- Watch the warning at 50%. Before the budget runs out, plan the reset at a time you choose,
  rather than when a job fails.
- **Do not raise `maxDeltaValueInSec`** to fit the lab's power-off pattern. That weakens the
  protection against a real clock attack for every repository (ADR-0006).
