#!/usr/bin/env python3
"""Restore test: back up known content, destroy it, restore it with Veeam and prove it is back.

1. Write random markers:
   - into hq-app01, a clustered Ubuntu guest (`/var/lib/restore-test/marker`);
   - into a share on hq-fs01 (`D:\\Shares\\IT\\restore-test\\marker.txt`, with its SHA-256).
2. Back up: the Hyper-V job (hq-app01 through the cluster) and the agent job of hq-fs01.
3. Destroy:
   - overwrite the guest's marker (a corrupted VM);
   - delete the file from the share.
4. Full VM restore of hq-app01 to its original location. The VM is re-registered as a cluster
   role and powered on. RTO is measured from the start of the restore until the guest answers
   SSH with the original marker. Then `playbooks/workloads.yml` puts the cluster role's settings
   back (Veeam registers the restored VM as a new role with default owners).
5. File-level restore of the marker to its original location on hq-fs01, from the agent backup.
   The SHA-256 must match.

RPO here is the age of the restore point when the restore starts. The scheduled RPO is the
job interval (24 h).

Usage: restore.py <report.md>       (scripts/backup-restore-test.sh)
"""
import datetime
import os
import secrets as rnd
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from remote import Win, ssh_key  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
GUEST = {"name": "hq-app01", "ip": "172.16.20.71", "marker": "/var/lib/restore-test/marker"}
FS = {"name": "hq-fs01", "ip": "172.16.20.21", "fqdn": "hq-fs01.corp.huylab.internal",
      "marker": r"D:\Shares\IT\restore-test\marker.txt"}
NODE = {"name": "hq-hv01", "ip": "172.16.20.31"}
HV_JOB, FS_JOB = "HV hq-hvc01 guests", "AGENT hq-fs01"
PWSH = r"C:\Program Files\PowerShell\7\pwsh.exe"
RTO_TARGET_S = 30 * 60  # full VM restore of a small guest, lab hardware


def veeam(win: Win, body: str) -> dict:
    """Run a Veeam PowerShell 7 snippet on the backup server; its 'key=value' lines come back as a dict."""
    script = (f"& '{PWSH}' -NoProfile -Command {{ $ErrorActionPreference = 'Stop'; "
              "Import-Module Veeam.Backup.PowerShell -WarningAction SilentlyContinue; "
              "Connect-VBRServer -Server localhost -ForceAcceptTlsCertificate | Out-Null; " + body + " }")
    out = win.ps(script)
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


HV_RUN = (f"$s = Start-VBRJob -Job (Get-VBRJob -Name '{HV_JOB}'); \"result=$($s.Result)\"; "
          "\"seconds=$([int]($s.EndTime - $s.CreationTime).TotalSeconds)\"; "
          "\"warnings=$(($s.GetTaskSessions() | ForEach-Object { $_.Logger.GetLog().UpdatedRecords } | "
          "Where-Object { $_.Status -ne 'ESucceeded' -and $_.Title -notmatch '^Processing finished' } | ForEach-Object Title) -join ' / ')\"")
# After a full VM restore the VM's disks are new: RCT has no change data for them, so the next
# backup reads the whole disk once and warns. That warning, and only that one, is expected.
CBT_RESET = "Cannot use CBT"


def hv_ok(r: dict) -> bool:
    warnings = [w for w in r.get("warnings", "").split(" / ") if w]
    return r.get("result") == "Success" or (r.get("result") == "Warning" and all(CBT_RESET in w for w in warnings))


def hv_observed(r: dict) -> str:
    note = " (CBT reset after a full VM restore: whole disk read once)" if r.get("result") == "Warning" and hv_ok(r) else ""
    return f"{r.get('result')} in {r.get('seconds')} s{note}" + ("" if hv_ok(r) else f"; {r.get('warnings', '')[:160]}")


def main(report_file: str) -> int:
    bkp = Win("hq-bkp01", "172.16.20.51", timeout=3600)
    fs = Win(FS["name"], FS["ip"])
    node = Win(NODE["name"], NODE["ip"])
    rows, events, failures = [], [], 0
    t0 = time.time()

    def event(text: str) -> None:
        events.append((f"{time.time() - t0:5.0f} s", text))
        print(f"--- [{time.time() - t0:4.0f}s] {text}", flush=True)

    def record(ok: bool, check: str, observed: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, check, observed))
        print(f"    [{'PASS' if ok else 'FAIL'}] {check} - {observed}", flush=True)

    # 1. Known content.
    vm_token, fs_token = rnd.token_hex(16), rnd.token_hex(16)
    rc, out = ssh_key(GUEST["ip"], f"sudo mkdir -p {os.path.dirname(GUEST['marker'])} && "
                      f"echo {vm_token} | sudo tee {GUEST['marker']} >/dev/null && sync && cat {GUEST['marker']}")
    record(rc == 0 and out == vm_token, f"{GUEST['name']}: marker written", f"{GUEST['marker']} = {vm_token[:8]}…")
    fs_hash = fs.ps(f"$f = '{FS['marker']}'; New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null; "
                    f"Set-Content -Path $f -Value '{fs_token}' -NoNewline; (Get-FileHash $f -Algorithm SHA256).Hash")
    record(len(fs_hash) == 64, f"{FS['name']}: marker written", f"{FS['marker']} SHA-256 {fs_hash[:12]}…")

    # 2. Backups.
    event(f"backup: {HV_JOB}")
    r = veeam(bkp, HV_RUN)
    record(hv_ok(r), f"backup job '{HV_JOB}'", hv_observed(r))
    event(f"backup: {FS_JOB}")
    r = veeam(bkp, f"Start-VBRComputerBackupJob -Job (Get-VBRComputerBackupJob | Where-Object Name -eq '{FS_JOB}') | Out-Null; "
                   f"$s = Get-VBRComputerBackupJobSession | Where-Object Name -eq '{FS_JOB}' | Sort-Object CreationTime | Select-Object -Last 1; "
                   "\"result=$($s.Result)\"; \"seconds=$([int]($s.EndTime - $s.CreationTime).TotalSeconds)\"")
    record(r.get("result") == "Success", f"backup job '{FS_JOB}'", f"{r.get('result')} in {r.get('seconds')} s")

    # 3. Destroy.
    ssh_key(GUEST["ip"], f"echo CORRUPTED | sudo tee {GUEST['marker']} >/dev/null && sync")
    gone = fs.ps(f"Remove-Item '{FS['marker']}' -Force; Test-Path '{FS['marker']}'")
    event("content destroyed: guest marker overwritten, share file deleted")
    record(ssh_key(GUEST["ip"], f"cat {GUEST['marker']}")[1] == "CORRUPTED" and gone == "False",
           "damage confirmed before restoring", "guest marker = CORRUPTED, share file absent")

    # 4. Full VM restore to the original location.
    event(f"full VM restore: {GUEST['name']} to its original location")
    start = time.time()
    r = veeam(bkp, f"$b = Get-VBRBackup -Name '{HV_JOB}'; "
                   f"$rp = Get-VBRRestorePoint -Backup $b -Name '{GUEST['name']}' | Sort-Object CreationTime | Select-Object -Last 1; "
                   "\"point=$($rp.CreationTime.ToString('o'))\"; \"age=$([int]((Get-Date) - $rp.CreationTime).TotalSeconds)\"; "
                   "$s = Start-VBRHvRestoreVM -RestorePoint $rp -PowerUp -RegisterAsClusterResource -PreserveVmID $true -Reason 'restore test'; "
                   "\"result=$($s.Result)\"; \"seconds=$([int]($s.EndTime - $s.CreationTime).TotalSeconds)\"; "
                   "\"log=$(($s.Logger.GetLog().UpdatedRecords | Where-Object Status -ne 'ESucceeded' | ForEach-Object Title) -join ' / ')\"")
    session_s = time.time() - start
    record(r.get("result") in ("Success", "Warning"), "Veeam full VM restore session",
           f"{r.get('result')} in {r.get('seconds')} s; restore point age {r.get('age')} s"
           + (f"; {r['log'][:120]}" if r.get("log") else ""))
    marker = ""
    while time.time() - start < RTO_TARGET_S:
        rc, marker = ssh_key(GUEST["ip"], f"cat {GUEST['marker']}", timeout=20)
        if rc == 0:
            break
        time.sleep(5)
    rto = time.time() - start
    event(f"{GUEST['name']} answers SSH after the restore")
    record(marker == vm_token, f"{GUEST['name']}: original marker is back (content verified)",
           f"{marker[:8]}… == {vm_token[:8]}…" if marker == vm_token else f"got {marker[:40]!r}")
    record(rto < RTO_TARGET_S, f"RTO (restore start to verified content) < {RTO_TARGET_S // 60} min",
           f"{rto:.0f} s (restore session {session_s:.0f} s)")
    state = node.ps(f"$g = Get-ClusterGroup -Name '{GUEST['name']}' -ErrorAction SilentlyContinue; "
                    "\"$($g.State) $($g.OwnerNode)\"")
    record(state.startswith("Online"), f"{GUEST['name']} is a clustered role again, online", state or "not in the cluster")
    # Veeam re-registers the restored VM as a new cluster role with default owners: converge it.
    owners = node.ps(f"(Get-ClusterOwnerNode -Group '{GUEST['name']}').OwnerNodes.Name -join ','")
    event("post-restore: playbooks/workloads.yml converges the cluster role")
    run = subprocess.run([os.path.join(HERE, "..", "..", "scripts", "ansible.sh"), "playbooks/workloads.yml", "--limit", "hyperv_nodes"],
                         capture_output=True, text=True)
    recap = next((" ".join(line.split(":", 1)[1].split()[:4]) for line in run.stdout.splitlines()
                  if line.startswith(NODE["name"]) and ":" in line), run.stdout[-200:])
    after = node.ps(f"(Get-ClusterOwnerNode -Group '{GUEST['name']}').OwnerNodes.Name -join ','")
    record(run.returncode == 0 and after == "hq-hv01,hq-hv02", "cluster role settings converged after the restore",
           f"preferred owners '{owners or 'none'}' -> '{after}' ({NODE['name']}: {recap})")

    # The backup chain continues after the restore.
    event(f"backup after the restore: {HV_JOB}")
    r = veeam(bkp, HV_RUN)
    record(hv_ok(r), f"backup job '{HV_JOB}' after the restore (chain continues)", hv_observed(r))

    # 5. File-level restore to the original location.
    event(f"file-level restore: {FS['marker']} on {FS['name']}")
    start = time.time()
    r = veeam(bkp, f"$b = Get-VBRBackup | Where-Object Name -like '{FS_JOB}*'; "
                   "$rp = Get-VBRRestorePoint -Backup $b | Sort-Object CreationTime | Select-Object -Last 1; "
                   "\"age=$([int]((Get-Date) - $rp.CreationTime).TotalSeconds)\"; "
                   "$flr = Start-VBRWindowsFileRestore -RestorePoint $rp -Reason 'restore test'; "
                   f"try {{ Start-VBRWindowsGuestItemRestore -FileRestore $flr -Path '{FS['marker']}' -RestorePolicy Overwrite | Out-Null; "
                   "\"result=Success\" } finally { Stop-VBRWindowsFileRestore -FileRestore $flr | Out-Null }")
    flr_s = time.time() - start
    got = fs.ps(f"if (Test-Path '{FS['marker']}') {{ (Get-FileHash '{FS['marker']}' -Algorithm SHA256).Hash }}")
    record(r.get("result") == "Success" and got == fs_hash, f"{FS['name']}: file restored, SHA-256 matches",
           f"{got[:12]}… == {fs_hash[:12]}… in {flr_s:.0f} s; restore point age {r.get('age')} s" if got == fs_hash
           else f"got {got[:16] or 'no file'}")
    fs.ps(f"Remove-Item (Split-Path '{FS['marker']}') -Recurse -Force")
    event("test file removed from the share")

    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    passed = len(rows) - failures
    with open(report_file, "w") as fh:
        fh.write("# Restore test report\n\n")
        fh.write("Generated by `scripts/backup-restore-test.sh`: known content is backed up, destroyed, and restored "
                 f"with Veeam. Full VM restore of {GUEST['name']} (clustered Hyper-V guest) and file-level restore on "
                 f"{FS['name']} (Veeam Agent), both from the immutable hardened repository.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{passed}/{len(rows)} passed** in {time.time() - t0:.0f} s\n")
        fh.write(f"- **Full VM restore RTO: {rto:.0f} s** (restore start to the original content verified over SSH)\n\n")
        fh.write("## Timeline\n\n| Time | Event |\n| --- | --- |\n")
        for t, text in events:
            fh.write(f"| {t.strip()} | {text} |\n")
        fh.write("\n## Checks\n\n| | Check | Observed |\n| --- | --- | --- |\n")
        for ok, check, observed in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {check} | {' '.join(observed.replace('|', '/').split())} |\n")
    print(f"--- {passed}/{len(rows)} passed - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
