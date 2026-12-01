# ADR-0006: Keep the time-shift protection at its default; no guest-agent exec on the hardened repository

- Status: Accepted
- Date: 2026-12-02
- Issue: #29

## Context

1. **Time-shift lock.** On 2026-12-01, every backup job to `hq-bkr01 hardened` failed with
   "repository time shift detected", and 3 of 60 backup files were left mutable.
   - The immutability service had summed 98,296 s of clock jumps (`moveTime`), above its
     86,400 s limit, and created `retainLock` (Veeam KB4482).
   - The jumps were the lab's power-offs: the RAM profiles had kept hq-bkr01 off for about 27 h.
     To the service, that is indistinguishable from an attacker moving the clock forward to
     expire immutability.
   - On 2026-12-02 the budget was already 38% used again (9.1 h off since the reset).
2. **Guest agent.** qemu-guest-agent runs in hq-bkr01 so Proxmox can shut it down cleanly. Its
   `guest-exec` and `guest-file-*` commands give whoever administers the hypervisor root
   command and file access. That access is silent, and it bypasses the repository's design:
   no SSH for the Veeam account, no root login, SSH only for the admin host's key.

## Decision

1. **Keep `maxDeltaValueInSec` at the default 86,400 s.**
   - Raising it to cover the lab's power-off pattern, say to a week, would also give a real
     attacker a week of clock movement before anything stops them.
   - Instead the lock is made **impossible to miss and safe to handle**:
     - profile switches and the release check stop on it, and warn at half the budget;
     - the hardening test fails on it, and on any mutable backup file;
     - a runbook tells a lab power-off from a clock attack, by comparing `moveTime` with the VM's
       power-off windows in the Proxmox task log;
     - the reset is a script that refuses unless the operator states they verified the cause and
       the clock is within 1 s of NTP. It never runs automatically.
2. **Block the guest agent's command, file and SSH-key RPCs on hq-bkr01**
   (`/etc/qemu/qemu-ga.conf`, `block-rpcs`). `guest-ping`, info and shutdown stay, so the RAM
   profiles still shut it down cleanly. The hardening test checks both sides.

## Consequences

- The lock will recur in the lab: the RAM profiles keep turning hq-bkr01 off. Each time costs a
  reset by the runbook, plus an active full of the affected jobs. That is deliberate friction:
  the same friction is what stops an attacker.
- A hypervisor administrator still controls the VM: console, disks, snapshots. Blocking the agent
  removes the silent, unlogged root path. Console access remains, and it appears in the Proxmox
  task log.
- Production would put the hardened repository on its own hardware, outside the hypervisor
  admins' reach. That is what Veeam recommends, and the lab cannot do it.
- Diagnosis on hq-bkr01 goes through SSH from the admin host, or the console, no longer through
  the guest agent.
