#!/usr/bin/env python3
"""DR drill - HQ repository lost: restore from the off-site copy at Branch (issue #25).

The primary hardened repository hq-bkr01 is gone, as if its disks had failed. While it is gone a
project folder is deleted from hq-fs01, and the attacker who owns the Veeam server also goes for
the off-site copy. The only backups left are the ones the copy job sent to br-bkr01.

1. Seed a project folder on hq-fs01's IT share (30 files) and record each SHA-256.
2. The nightly backup runs: the agent job of hq-fs01 writes restore point P to hq-bkr01.
3. The backup copy job (immediate mode) sends P across the WAN to br-bkr01. Measured: the copy
   lag, from P being written to the copy session of P ending in Success. Veeam lists the copied point
   as soon as the task starts, long before its data is there: until the task succeeds the point
   is "unrecoverable", and its file only turns immutable when the session ends (measured).
4. Work continues: a file is written after the backup. It is in no restore point.
5. Failure: hq-bkr01 is powered off hard (no clean shutdown) and the folder is deleted.
6. The attacker, administrator of hq-bkp01, goes for the off-site copy: disables the copy job
   (a running job holds its backup), then Remove-VBRRestorePoint on P's copy and Remove-VBRBackup
   -FromDisk on the whole off-site backup. Veeam's deletion task must refuse the immutable files;
   root on br-bkr01 cannot rename or rewrite them either. The copy job is enabled again at the
   end, whatever happens.
7. The folder is restored with file-level restore from the copy of P on br-bkr01, read across the
   WAN, to its original location.
8. Verify every file's hash; the post-backup file is lost (the RPO).
9. hq-bkr01 is started again, whatever happened above, and its time-shift budget is reported:
   the power cut spends it (issue #29).

RTO: from the failure to the folder verified. RPO: age of P at the failure (the copy lag is part
of it: a point that has not reached Branch yet does not survive the loss of HQ).

Usage: offsite.py <report.md>       (scripts/dr-drill.sh offsite)
"""
import datetime
import json
import os
import shlex
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import pve  # noqa: E402
import repo_lock  # noqa: E402
from drill import BKP, Drill, age_s, agent_backup, veeam  # noqa: E402
from remote import Win, ssh_key, wait_port  # noqa: E402

FS = {"name": "hq-fs01", "ip": "172.16.20.21"}
HQ, BR = "hq-bkr01", "br-bkr01"
JOB, COPY_JOB = "AGENT hq-fs01", "COPY off-site br-bkr01"
OFFSITE_REPO = "br-bkr01 off-site"
ROOT = r"D:\Shares\IT\dr-drill-offsite"
LATE = ROOT + r"\written-after-backup.txt"
COPY_TIMEOUT_S = 30 * 60
RTO_TARGET_S = 60 * 60  # files back from the other site, read across the WAN

SEED = r"""
$ErrorActionPreference = 'Stop'
$root = '%ROOT%'
if (Test-Path $root) { Remove-Item $root -Recurse -Force }
New-Item -ItemType Directory -Force $root | Out-Null
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
foreach ($i in 1..30) {
    $buf = New-Object byte[] (16KB * $i)
    $rng.GetBytes($buf)
    [IO.File]::WriteAllBytes((Join-Path $root ("drawing-{0:d3}.bin" -f $i)), $buf)
}
"""
STATE = r"""
$out = @{}
if (Test-Path '%ROOT%') { foreach ($f in Get-ChildItem '%ROOT%' -File) { $out[$f.Name] = (Get-FileHash $f.FullName -Algorithm SHA256).Hash } }
$out | ConvertTo-Json -Compress
"""
# The off-site copies of hq-fs01's restore points: id@creation time (the copy keeps the source's).
OFFSITE_POINTS = ("$b = @(Get-VBRBackup | Where-Object { $_.JobName -eq '%COPY%' -or $_.GetRepository().Name -eq '%REPO%' }); "
                  "$p = foreach ($x in $b) { Get-VBRRestorePoint -Backup $x | Where-Object Name -like 'hq-fs01*' }; "
                  "\"points=$(($p | Sort-Object CreationTime | ForEach-Object { $_.Id.ToString() + '@' + "
                  "$_.CreationTime.ToUniversalTime().ToString('o') }) -join ',')\"; "
                  "\"backups=$(($b | ForEach-Object { $_.Id.ToString() + '@' + $_.Name }) -join ',')\""
                  ).replace("%COPY%", COPY_JOB).replace("%REPO%", OFFSITE_REPO)
# The copy job's session for a source restore point, found by the line its task logs for it. The
# copy is done when that session has ended in Success: Veeam sets the immutable flag on the new
# file at the end of the session, not of the task (measured: 24 s later).
COPY_TASK = r"""
$rp = Get-VBRRestorePoint | Where-Object Id -eq '%POINT%'
$tag = "Copying restore point $($rp.CreationTime.ToString()) *"  # culture format, as Veeam logs it
$hits = foreach ($s in (Get-VBRBackupSession | Where-Object JobName -like '%COPY%*')) {  # child sessions: '<job>\<source job> - <object>'
    foreach ($t in (Get-VBRTaskSession -Session $s)) {
        if ($t.Logger.GetLog().UpdatedRecords | Where-Object Title -like $tag) { [pscustomobject]@{ S = $s; T = $t } } } }
$last = $hits | Sort-Object { $_.T.Progress.StartTimeLocal } | Select-Object -Last 1
"status=$(if ($last.S.State -eq 'Stopped') { $last.S.Result } else { $last.S.State })"; "tries=$(@($hits).Count)"
""".replace("%COPY%", COPY_JOB)
# Veeam's deletion task log, as in the ransomware drill.
DELETE_LOG = r"""
$since = [DateTimeOffset]::FromUnixTimeSeconds(%SINCE%).LocalDateTime
$logs = Get-ChildItem 'C:\ProgramData\Veeam\Backup' -Recurse -Filter 'Task.DeleteBackup_*.log' | Where-Object LastWriteTime -gt $since
$lines = $logs | Select-String -Pattern 'Unable to delete \d+ immutable backup files', 'saved due to Immutability'
"refused=$(($lines | Where-Object Line -match 'Unable to delete' | ForEach-Object { ($_.Line -replace '^.*(Unable to delete \d+ immutable backup files).*$', '$1') } | Select-Object -Unique) -join ' / ')"
"saved=$(@($lines | Where-Object Line -match 'saved due to Immutability').Count)"
"""
# Root on the repository: operations that would precede deleting or rewriting a file, and that
# leave it unchanged if they succeed (ransomware drill).
ROOT_PROBE = r"""n=0; imm=0; ren=0; wr=0
while IFS= read -r -d '' f; do
  n=$((n+1))
  lsattr -- "$f" | cut -c1-22 | grep -q i && imm=$((imm+1))
  if mv -- "$f" "$f.x" 2>/dev/null; then mv -- "$f.x" "$f"; else ren=$((ren+1)); fi
  truncate -s "$(stat -c %s -- "$f")" -- "$f" 2>/dev/null || wr=$((wr+1))
done < <(find "$1" -path '*hq-fs01*' \( -name '*.vbk' -o -name '*.vib' \) -print0)
echo "files=$n"; echo "immutable=$imm"; echo "rename_eperm=$ren"; echo "write_eperm=$wr"
"""


def state(fs: Win) -> dict:
    out = fs.ps(STATE.replace("%ROOT%", ROOT))
    return json.loads(out) if out else {}


def offsite(bkp: Win) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    r = veeam(bkp, OFFSITE_POINTS)
    split = lambda v: [tuple(x.split("@", 1)) for x in v.split(",") if "@" in x]  # noqa: E731
    return split(r.get("points", "")), split(r.get("backups", ""))


def same_time(a: str, b: str) -> bool:
    ts = lambda s: datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()  # noqa: E731
    return abs(ts(a) - ts(b)) < 2


def main(report_file: str) -> int:
    d = Drill("offsite", "HQ backup repository lost",
              f"The primary repository hq-bkr01 is powered off hard, as if its disks had failed; a project folder "
              f"(`{ROOT}`, 30 files) is deleted from hq-fs01, and the attacker who owns the Veeam server tries to "
              "delete the off-site copy too. The folder is restored from the copy at Branch (br-bkr01, immutable), "
              "read across the WAN.")
    bkp, fs = Win(BKP["name"], BKP["ip"], timeout=3600), Win(FS["name"], FS["ip"], timeout=300)
    hq = repo_lock.REPOS[HQ]
    br = repo_lock.REPOS[BR]
    budget_before = repo_lock.state(HQ)

    fs.ps(SEED.replace("%ROOT%", ROOT))
    original = state(fs)
    d.check(len(original) == 30, "project folder seeded", f"{len(original)} files in {ROOT}")

    d.event(f"nightly backup: {JOB} -> {HQ}")
    r = agent_backup(bkp, JOB)
    point = r.get("point", "")
    t_written = time.time()
    d.check(r.get("result") == "Success", f"backup job '{JOB}'", f"{r.get('result')} in {r.get('seconds')} s, restore point {point}")

    d.event(f"backup copy job '{COPY_JOB}' (immediate mode) sends the point to {BR}")
    task = {}
    while time.time() - t_written < COPY_TIMEOUT_S and task.get("status") != "Success":
        time.sleep(15)
        task = veeam(bkp, COPY_TASK.replace("%POINT%", r.get("point_id", "")))
    copy_lag = time.time() - t_written
    copied = next((p for p in offsite(bkp)[0] if point and same_time(p[1], point)), None)
    d.check(task.get("status") == "Success" and copied is not None,
            f"restore point copied to {BR}: copy session Success (copy lag < {COPY_TIMEOUT_S // 60} min)",
            f"copy session {task.get('status')} after {copy_lag:.0f} s ({task.get('tries')} task(s)), point at Branch: {bool(copied)}")
    if copied:
        d.event(f"copy complete at Branch ({copy_lag:.0f} s after the backup)")

    fs.ps(f"Set-Content -Path '{LATE}' -Value 'written after the last backup'")
    d.event("work continues: a file is written after the backup")

    try:
        pve.wait_task(pve.api("POST", f"qemu/{hq['vmid']}/status/stop", [])["data"])
        fs.ps(f"Remove-Item '{ROOT}' -Recurse -Force")
        t_fail = time.time()
        d.event(f"FAILURE: {HQ} powered off hard (primary repository lost), folder deleted ({ROOT})")
        d.rpo_s = age_s(point, t_fail) if point else None
        probe = veeam(bkp, "$c = New-Object Net.Sockets.TcpClient; "
                           f"$ok = $c.ConnectAsync('{hq['ip']}', 6162).Wait(3000) -and $c.Connected; $c.Dispose(); "
                           "\"dm=$(if ($ok) {'open'} else {'closed'})\"")
        d.check(not state(fs) and pve.status(hq["vmid"]) == "stopped" and probe.get("dm") == "closed", "damage confirmed",
                f"folder absent; {HQ} VM {pve.status(hq['vmid'])}, its Data Mover (6162) {probe.get('dm')} from {BKP['name']}")

        d.event(f"ATTACK on the off-site copy from {BKP['name']} (attacker is its administrator)")
        before_attack, backups = offsite(bkp)
        t_attack = time.time()
        r = veeam(bkp, f"$j = Get-VBRJob -Name '{COPY_JOB}'; Disable-VBRJob -Job $j | Out-Null; "
                       "if ($j.GetLastState() -ne 'Stopped') { Stop-VBRJob -Job $j | Out-Null }; \"job=$((Get-VBRJob -Name $j.Name).GetLastState())\"; "
                       f"$rp = Get-VBRRestorePoint | Where-Object Id -eq '{copied[0] if copied else ''}'; "
                       "try { Remove-VBRRestorePoint -Oib $rp -Confirm:$false; \"rp=ALLOWED\" } catch { \"rp=$($_.Exception.Message -replace '\\s+', ' ')\" }; "
                       f"$b = @(Get-VBRBackup | Where-Object {{ $_.GetRepository().Name -eq '{OFFSITE_REPO}' }}); "
                       "try { Remove-VBRBackup -Backup $b -FromDisk -Confirm:$false; \"backup=ALLOWED\" } catch { \"backup=$($_.Exception.Message -replace '\\s+', ' ')\" }")
        accepted = lambda v: "accepted (no error)" if v == "ALLOWED" else f"error: {v[:160]}"  # noqa: E731
        d.event(f"attacker: copy job '{COPY_JOB}' disabled and stopped ({r.get('job')})")
        d.event(f"attacker: Remove-VBRRestorePoint (off-site copy of P) -> {accepted(r.get('rp', '?'))}")
        d.event(f"attacker: Remove-VBRBackup -FromDisk (the whole off-site backup) -> {accepted(r.get('backup', '?'))}")
        refused = {}
        for _ in range(12):
            refused = veeam(bkp, DELETE_LOG.replace("%SINCE%", str(int(t_attack))))
            if refused.get("refused"):
                break
            time.sleep(10)
        d.check(bool(refused.get("refused")), "Veeam's deletion task refused the immutable off-site files (Task.DeleteBackup log)",
                f"{refused.get('refused', 'no refusal logged')}; {refused.get('saved', '0')} chains 'saved due to Immutability'")
        after_attack, rescanned = offsite(bkp)[0], ""
        if not copied or not any(p[0] == copied[0] for p in after_attack):
            # Removed from Veeam's database, files still on disk: a rescan imports them again.
            veeam(bkp, f"Rescan-VBREntity -Entity (Get-VBRBackupRepository -Name '{OFFSITE_REPO}') -Wait | Out-Null")
            after_attack, rescanned = offsite(bkp)[0], " (after a rescan of the off-site repository)"
        survivor = next((p for p in after_attack if same_time(p[1], point)), None) if point else None
        d.check(survivor is not None and len(after_attack) >= len(before_attack),
                "the off-site copy of P still in Veeam after the attack",
                f"{len(after_attack)}/{len(before_attack)} off-site points of hq-fs01{rescanned}")
        rc, out = ssh_key(br["ip"], f"sudo bash -c {shlex.quote(ROOT_PROBE)} _ /mnt/veeamrepo/backups")
        res = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        n = res.get("files", "0")
        d.check(rc == 0 and int(n) > 0 and res.get("immutable") == n and res.get("rename_eperm") == n and res.get("write_eperm") == n,
                f"root on {BR}: rename / open for writing every hq-fs01 backup file of the copy",
                f"{n} files: immutable {res.get('immutable')}, rename refused {res.get('rename_eperm')}, write refused {res.get('write_eperm')}")

        d.event(f"INCIDENT RESPONSE: restore the folder from the off-site copy on {BR}")
        r = veeam(bkp, f"$rp = Get-VBRRestorePoint | Where-Object Id -eq '{survivor[0] if survivor else ''}'; "
                       "\"repo=$($rp.GetRepository().Name)\"; "
                       "try { $flr = Start-VBRWindowsFileRestore -RestorePoint $rp -Reason 'DR drill: HQ repository lost'; "
                       f"try {{ Start-VBRWindowsGuestItemRestore -FileRestore $flr -Path '{ROOT}' -RestorePolicy Overwrite | Out-Null; \"result=Success\" }} "
                       "finally { Stop-VBRWindowsFileRestore -FileRestore $flr | Out-Null } } "
                       "catch { \"result=$($_.Exception.Message -replace '\\s+', ' ')\" }")
        restored = state(fs)
        d.rto_s = time.time() - t_fail
        d.event("folder verified")
        d.check(r.get("result") == "Success" and r.get("repo") == OFFSITE_REPO, "Veeam file-level restore from the off-site copy",
                f"restore point in '{r.get('repo')}', {len(restored)} files written" if r.get("result") == "Success"
                else f"{r.get('result', '?')[:200]}")
        same = [f for f in original if restored.get(f) == original[f]]
        d.check(len(same) == len(original), "every file matches its original SHA-256", f"{len(same)}/{len(original)}")
        late = LATE[len(ROOT) + 1:]
        d.check(late not in restored, "the file written after the backup is lost (inside the RPO window)",
                f"'{late}' absent" + (f" - {d.rpo_s:.0f} s of work lost" if d.rpo_s is not None else ""))
        d.check(d.rto_s < RTO_TARGET_S, f"RTO < {RTO_TARGET_S // 60} min", f"{d.rto_s:.0f} s")
    finally:
        pve.start(hq["vmid"])
        up = wait_port(hq["ip"], 22, timeout=600)
        d.event(f"{HQ} started again (SSH after {up:.0f} s)")
        on = veeam(bkp, f"$j = Get-VBRJob -Name '{COPY_JOB}'; if (-not $j.IsScheduleEnabled) {{ Enable-VBRJob -Job $j | Out-Null }}; "
                        f"\"enabled=$((Get-VBRJob -Name '{COPY_JOB}').IsScheduleEnabled)\"")
        d.event(f"copy job enabled again ({on.get('enabled')})")
        fs.ps(f"if (Test-Path '{ROOT}') {{ Remove-Item '{ROOT}' -Recurse -Force }}")
        d.event("drill folder removed")

    after = repo_lock.state(HQ)
    d.check(not after.get("lock") and after.get("mutable") == 0,
            f"{HQ} back without a time-shift lock, every backup file immutable",
            f"retainLock {'PRESENT' if after.get('lock') else 'absent'}, {after.get('mutable')} mutable of {after.get('files')}; "
            f"the power cut spent {after['move'] - budget_before['move']} s of its budget ({100 * after['used']:.0f}% used)")
    d.notes.append(f"Copy lag: the restore point reached Branch {copy_lag:.0f} s after it was written. Until then, losing "
                   "HQ loses it too: the off-site RPO is the backup interval plus that lag.")
    d.notes.append("The restore reads the backup across the WireGuard WAN, shaped to 200 Mbit/s by br-fw01 and throttled "
                   "to 150 Mbit/s by Veeam's traffic rule (companion repo #50, this repo's backup_servers vars).")
    return d.write(report_file)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
