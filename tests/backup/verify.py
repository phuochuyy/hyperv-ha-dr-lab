#!/usr/bin/env python3
"""Automated restore verification (issue #26, ADR-0007): the "0 errors" of 3-2-1-1-0.

Veeam CE has no SureBackup (no virtual lab, no content scan: measured, see the ADR). This is the
same idea built from what CE has. For the latest restore point of each clustered guest:

1. Integrity: Veeam's backup health check on the job's backup (block checksums).
2. Boot: Instant VM Recovery as `verify-<vm>` on the Hyper-V node with the most free memory,
   powered on with every NIC disconnected - isolated from production, so the copy can never
   answer at the production address or talk to anything.
3. Heartbeat: Hyper-V's Heartbeat integration service reaches OK (the kernel and its
   integration driver run).
4. Application: the guest's own HTTP check, reported through Hyper-V KVP (role hv_guest's
   beacon) - no network needed. The value must be FRESH: a restored disk carries the last value
   written before the backup, so a value older than the recovery start, or from another host
   name, does not count (measured: the stale value is there at boot).
5. The instant recovery is stopped and the copy removed, whatever happened.

A point passes only if all of it holds. Every run appends to the history in
docs/backup/verify-history.md.

--prove-detection shows that a bad point is caught (acceptance of #26). It breaks the production
guests in ways that do not touch them while they run, takes a backup, repairs them at once, then
verifies the bad points and expects FAIL:
- hq-app01: the health page is disabled at boot (application broken, the OS fine);
- hq-app02: GRUB's configuration is hidden (the restored copy cannot boot);
then a fresh backup is taken and verified as the positive control.

Usage: verify.py <report.md> [--prove-detection]     (scripts/restore-verify.sh)
"""
import datetime
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from drill import BKP, veeam  # noqa: E402
from remote import Win, ssh_key  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
JOB = "HV hq-hvc01 guests"
GUESTS = {"hq-app01": "172.16.20.71", "hq-app02": "172.16.20.72"}
NODES = {"hq-hv01": "172.16.20.31", "hq-hv02": "172.16.20.32"}
NEED_MB = 1300  # the restored VM starts with its configured startup memory (1024 MB in older points)
BOOT_TIMEOUT_S = 240
APP_TIMEOUT_S = 180
HISTORY = os.path.join(HERE, "..", "..", "docs", "backup", "verify-history.md")
HISTORY_TAG = "<!-- verify-history:rows -->"

# State of the restored VM on its node: power, heartbeat, NIC isolation, the KVP health value.
VM_STATE = r"""
$vm = Get-VM -Name '%N%' -ErrorAction SilentlyContinue
if (-not $vm) { 'state=absent'; return }
"state=$($vm.State)"
"heartbeat=$((Get-VMIntegrationService -VM $vm -Name Heartbeat).PrimaryStatusDescription)"
"nics=$((Get-VMNetworkAdapter -VM $vm | ForEach-Object { "$($_.Connected)" }) -join ',')"
$k = Get-CimInstance -Namespace root\virtualization\v2 -ClassName Msvm_ComputerSystem -Filter "ElementName='%N%'" |
    Get-CimAssociatedInstance -ResultClassName Msvm_KvpExchangeComponent
foreach ($x in $k.GuestExchangeItems) {
    $d = [xml]$x
    # InnerText: a value with markup in it would otherwise come back as an XmlElement
    if (($d.INSTANCE.PROPERTY | Where-Object NAME -eq Name).InnerText -eq 'GuestHealth') {
        "health=$(($d.INSTANCE.PROPERTY | Where-Object NAME -eq Data).InnerText)" }
}
"""
FREE_MB = "[int]((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024)"


def commit() -> str:
    c = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        c += " (dirty - uncommitted changes)"
    return c


def health_check(bkp: Win) -> dict:
    """Veeam's backup health check on the job's backup: result and duration."""
    return veeam(bkp, f"$t = Get-Date; $s = Start-VBRBackupHealthCheck -Backup (Get-VBRBackup -Name '{JOB}'); "
                      "\"result=$($s.Result)\"; \"seconds=$([int]((Get-Date) - $t).TotalSeconds)\"")


def backup_now(bkp: Win) -> dict:
    return veeam(bkp, f"$j = Get-VBRJob -Name '{JOB}'; Start-VBRJob -Job $j | Out-Null; "
                      "$s = Get-VBRBackupSession | Where-Object JobName -eq $j.Name | Sort-Object CreationTime | Select-Object -Last 1; "
                      "\"result=$($s.Result)\"; \"seconds=$([int]($s.EndTime - $s.CreationTime).TotalSeconds)\"")


def latest_point(bkp: Win, vm: str) -> dict:
    return veeam(bkp, f"$rp = Get-VBRRestorePoint -Backup (Get-VBRBackup -Name '{JOB}') -Name '{vm}' | Sort-Object CreationTime | Select-Object -Last 1; "
                      "\"id=$($rp.Id)\"; \"time=$($rp.CreationTime.ToString('yyyy-MM-dd HH:mm'))\"")


def kv(text: str) -> dict:
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def verify_vm(bkp: Win, vm: str, point: dict) -> dict:
    """Boot one restore point isolated and check it. Returns the measurements and a verdict."""
    res = {"vm": vm, "point": point.get("time", "?"), "boot_s": None, "app_s": None, "reason": ""}
    free = {n: int(Win(n, ip).ps(FREE_MB)) for n, ip in NODES.items()}
    node = max(free, key=free.get)
    res["node"] = f"{node} ({free[node]} MB free)"
    if free[node] < NEED_MB:
        res["reason"] = f"no node with {NEED_MB} MB free: {free}"
        return res
    hv, name = Win(node, NODES[node]), f"verify-{vm}"
    t0 = time.time()
    r = veeam(bkp, f"$rp = Get-VBRRestorePoint -Backup (Get-VBRBackup -Name '{JOB}') -Name '{vm}' | Where-Object Id -eq '{point['id']}'; "
                   f"try {{ Start-VBRHvInstantRecovery -RestorePoint $rp -Server (Get-VBRServer -Name '{node}') -VMName '{name}' "
                   "-PowerUp $true -NICsEnabled $false -PreserveVmID $false -PreserveMACs $false "
                   "-Reason 'Restore verification (#26)' | Out-Null; \"ir=started\" } "
                   "catch { \"ir=$($_.Exception.Message -replace '\\s+', ' ')\" }")
    try:
        if r.get("ir") != "started":
            res["reason"] = f"instant recovery: {r.get('ir', '?')[:160]}"
            return res
        last, health = {}, ""
        while time.time() - t0 < BOOT_TIMEOUT_S + APP_TIMEOUT_S:
            last = kv(hv.ps(VM_STATE.replace("%N%", name)))
            if last.get("state") == "Running" and last.get("nics", "x").replace("False", "").strip(",") == "":
                res["isolated"] = True
            if res["boot_s"] is None and last.get("heartbeat") == "OK":
                res["boot_s"] = time.time() - t0
            parts = last.get("health", "").split()
            if len(parts) >= 3 and parts[2] == vm and int(parts[1]) >= t0 - 5:  # fresh, from this host
                health = last["health"]
                if parts[0] == "ok":
                    res["app_s"] = time.time() - t0
                    break
            if res["boot_s"] is None and time.time() - t0 > BOOT_TIMEOUT_S:
                break
            time.sleep(5)
        if last.get("nics") and not res.get("isolated"):
            res["reason"] = f"NOT isolated: NIC connected ({last.get('nics')})"
        elif res["boot_s"] is None:
            res["reason"] = f"no heartbeat within {BOOT_TIMEOUT_S} s (state {last.get('state')}, heartbeat '{last.get('heartbeat', '')}')"
        elif res["app_s"] is None:
            res["reason"] = ("application check failed: " + health) if health else \
                f"no fresh application report within {APP_TIMEOUT_S} s of the heartbeat (last: '{last.get('health', 'none')}')"
        return res
    finally:
        veeam(bkp, f"$ir = Get-VBRInstantRecovery | Where-Object VMName -eq '{name}'; "
                   "if ($ir) { Stop-VBRInstantRecovery -InstantRecovery $ir | Out-Null }; \"stopped=1\"")
        gone = False
        for _ in range(24):
            if kv(hv.ps(VM_STATE.replace("%N%", name))).get("state") == "absent":
                gone = True
                break
            time.sleep(5)
        res["cleaned"] = gone


def fmt(s):
    return "-" if s is None else f"{s:.0f} s"


def run_verify(bkp: Win, record, label: str) -> list[dict]:
    """Verify the latest point of every guest; one check row per guest."""
    hc = health_check(bkp)
    record(hc.get("result") == "Success", f"{label}: Veeam backup health check of '{JOB}'",
           f"{hc.get('result')} in {hc.get('seconds')} s")
    out = []
    for vm in GUESTS:
        point = latest_point(bkp, vm)
        res = verify_vm(bkp, vm, point)
        res["health_check"] = hc.get("result")
        res["ok"] = not res["reason"] and hc.get("result") == "Success"
        out.append(res)
        print(f"    {vm} {point.get('time')}: boot {fmt(res['boot_s'])}, app {fmt(res['app_s'])} on {res.get('node')}"
              f" - {'PASS' if res['ok'] else 'FAIL: ' + res['reason']}", flush=True)
    return out


def append_history(results: list[dict], run_at: datetime.datetime, kind: str) -> None:
    with open(HISTORY) as fh:
        text = fh.read()
    rows = "".join(f"| {run_at:%Y-%m-%d %H:%M} | {kind} | {r['vm']} | {r['point']} | {r.get('health_check')} | "
                   f"{fmt(r['boot_s'])} | {fmt(r['app_s'])} | {'✅ PASS' if r['ok'] else '❌ FAIL: ' + r['reason'][:120].replace('|', '/')} |\n"
                   for r in results)
    with open(HISTORY, "w") as fh:
        fh.write(text.replace(HISTORY_TAG, rows + HISTORY_TAG))


def break_guests() -> None:
    """Bad points without touching the running guests: the unit is only disabled (not stopped),
    and GRUB's configuration is only read at the next boot."""
    for cmd, ip in (("sudo systemctl disable guest-health", GUESTS["hq-app01"]),
                    ("sudo mv /boot/grub/grub.cfg /boot/grub/grub.cfg.verify-hidden", GUESTS["hq-app02"])):
        rc, out = ssh_key(ip, cmd)
        if rc:
            raise RuntimeError(f"{ip}: {cmd}: {out[-200:]}")


def repair_guests() -> str:
    out = []
    for cmd, ip in (("sudo systemctl enable --quiet guest-health; systemctl is-enabled guest-health", GUESTS["hq-app01"]),
                    ("test -f /boot/grub/grub.cfg.verify-hidden && sudo mv /boot/grub/grub.cfg.verify-hidden /boot/grub/grub.cfg; "
                     "test -s /boot/grub/grub.cfg && echo grub.cfg-present", GUESTS["hq-app02"])):
        out.append(ssh_key(ip, cmd)[1].splitlines()[-1:] or ["?"])
    return ", ".join(o[0] for o in out)


def main(report_file: str, prove: bool) -> int:
    rows, failures, t_start = [], 0, time.time()

    def record(ok: bool, check: str, observed: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, check, observed))
        print(f"    [{'PASS' if ok else 'FAIL'}] {check} - {observed}", flush=True)

    bkp = Win(BKP["name"], BKP["ip"], timeout=3600)
    run_at = datetime.datetime.now().astimezone()
    tables = []
    if prove:
        print("--- breaking the production guests' next boot (not the running guests)", flush=True)
        try:
            break_guests()
            b = backup_now(bkp)
            record(b.get("result") in ("Success", "Warning"), "backup of the deliberately bad state",
                   f"{b.get('result')} in {b.get('seconds')} s")
        finally:
            fixed = repair_guests()
        record(fixed == "enabled, grub.cfg-present", "production guests repaired right after the backup", fixed)
        bad = run_verify(bkp, record, "bad points")
        tables.append(("Bad points (must FAIL)", bad))
        append_history(bad, run_at, "detection: bad points")
        expect = {"hq-app01": "application check failed", "hq-app02": "no heartbeat"}
        for r in bad:
            record(not r["ok"] and r["reason"].startswith(expect[r["vm"]]),
                   f"{r['vm']}: the bad point is detected ({expect[r['vm']]})",
                   f"verdict {'PASS' if r['ok'] else 'FAIL'}: {r['reason'] or 'no error found'}")
            record(r.get("cleaned", False), f"{r['vm']}: the verification copy removed", "removed" if r.get("cleaned") else "STILL PRESENT")
        b = backup_now(bkp)
        record(b.get("result") in ("Success", "Warning"), "fresh backup after the repair", f"{b.get('result')} in {b.get('seconds')} s")

    good = run_verify(bkp, record, "latest points")
    tables.append(("Latest points" + (" (positive control)" if prove else ""), good))
    append_history(good, run_at, "positive control" if prove else "verification")
    for r in good:
        record(r["ok"], f"{r['vm']}: latest point boots isolated, heartbeat OK, application answers",
               f"point {r['point']}: boot {fmt(r['boot_s'])}, application {fmt(r['app_s'])}, on {r.get('node')}"
               + ("" if r["ok"] else f" - {r['reason']}"))
        record(r.get("isolated", False), f"{r['vm']}: the copy ran with every NIC disconnected", "isolated" if r.get("isolated") else "NOT isolated")
        record(r.get("cleaned", False), f"{r['vm']}: the verification copy removed", "removed" if r.get("cleaned") else "STILL PRESENT")

    passed = len(rows) - failures
    with open(report_file, "w") as fh:
        fh.write("# Restore verification report\n\n")
        fh.write("Generated by `scripts/restore-verify.sh" + (" --prove-detection" if prove else "") + "` (issue #26, "
                 "[ADR-0007](../adr/0007-restore-verification-without-surebackup.md)). Each restore point is booted with "
                 "Instant VM Recovery, isolated (every NIC disconnected), and must show a Hyper-V heartbeat and a fresh "
                 "application report through KVP; Veeam's backup health check covers the block checksums. History: "
                 "[verify-history.md](verify-history.md).\n\n")
        fh.write(f"- Run: {run_at:%Y-%m-%d %H:%M %Z} - commit `{commit()}`\n")
        fh.write(f"- Result: **{passed}/{len(rows)} passed** in {time.time() - t_start:.0f} s\n")
        for title, res in tables:
            fh.write(f"\n## {title}\n\n| VM | Restore point | Node | Boot (heartbeat) | Application | Verdict |\n"
                     "| --- | --- | --- | --- | --- | --- |\n")
            for r in res:
                fh.write(f"| {r['vm']} | {r['point']} | {r.get('node', '-')} | {fmt(r['boot_s'])} | {fmt(r['app_s'])} | "
                         f"{'✅ PASS' if r['ok'] else '❌ FAIL: ' + r['reason'].replace('|', '/')} |\n")
        fh.write("\n## Checks\n\n| | Check | Observed |\n| --- | --- | --- |\n")
        for ok, check, observed in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {check} | {' '.join(observed.replace('|', '/').split())} |\n")
    print(f"--- {passed}/{len(rows)} passed - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1 or any(a not in ("--prove-detection",) for a in sys.argv[1:] if a.startswith("--")):
        sys.exit(__doc__)
    sys.exit(main(args[0], "--prove-detection" in sys.argv))
