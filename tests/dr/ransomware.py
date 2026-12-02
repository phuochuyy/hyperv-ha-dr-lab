#!/usr/bin/env python3
"""DR drill - ransomware: a share is encrypted and the attacker owns the Veeam server.

The attack:
1. Seed a test folder on hq-fs01's Finance share (40 files) and record the SHA-256 of each.
2. The nightly backup runs: restore point P_clean.
3. Infection: every file is encrypted in place with a key nobody keeps (AES-256), renamed to
   *.locked, and a ransom note is dropped.
4. The next backup runs before anyone notices: restore point P_infected holds the encrypted files.
5. The attacker, now administrator of hq-bkp01, tries to destroy the backups:
   - Veeam: Remove-VBRRestorePoint on P_clean, then Remove-VBRBackup -FromDisk for the whole job;
   - SSH from hq-bkp01 to the repository.
6. Even root on the repository cannot delete or change a restore point's file while it is
   immutable. The drill shows this with operations that change nothing if they ever succeed:
   - rename it back and forth;
   - open it for writing and truncate it to its own size.
   An attacker with root could clear the attribute, which is why nothing can reach root there
   (docs/backup/hardened-repo-report.md).

The response:
7. The incident is declared. The clean point is chosen: the newest restore point created before
   the infection. The encrypted folder is wiped and restored from that point.
8. Verify: every file matches its original hash; no *.locked file and no ransom note remain.

RTO is measured from the incident being declared to the data verified (the time before that is
the attacker's). RPO is the age of P_clean when the infection started.

Usage: ransomware.py <report.md>       (scripts/dr-drill.sh ransomware)
"""
import datetime
import json
import os
import shlex
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from drill import BKP, Drill, age_s, agent_backup, veeam  # noqa: E402
from remote import Win, ssh_key  # noqa: E402

FS = {"name": "hq-fs01", "ip": "172.16.20.21"}
REPO = {"name": "hq-bkr01", "ip": "172.16.20.52", "path": "/mnt/veeamrepo/backups/AGENT hq-fs01"}
JOB = "AGENT hq-fs01"
ROOT = r"D:\Shares\Finance\dr-drill-ransomware"
NOTE = "README-RESTORE-YOUR-FILES.txt"
RTO_TARGET_S = 60 * 60

SEED = r"""
$ErrorActionPreference = 'Stop'
$root = '%ROOT%'
if (Test-Path $root) { Remove-Item $root -Recurse -Force }
New-Item -ItemType Directory -Force $root | Out-Null
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
foreach ($i in 1..40) {
    $buf = New-Object byte[] (4KB * $i)
    $rng.GetBytes($buf)
    $ext = @('xlsx', 'docx', 'pdf', 'csv')[$i % 4]
    [IO.File]::WriteAllBytes((Join-Path $root ("invoice-{0:d3}.{1}" -f $i, $ext)), $buf)
}
"""
# The "ransomware": AES-256 with a random key that is thrown away, original deleted.
ENCRYPT = r"""
$ErrorActionPreference = 'Stop'
$aes = [Security.Cryptography.Aes]::Create(); $aes.KeySize = 256; $aes.GenerateKey(); $aes.GenerateIV()
$n = 0
foreach ($f in Get-ChildItem '%ROOT%' -File) {
    $plain = [IO.File]::ReadAllBytes($f.FullName)
    $enc = $aes.CreateEncryptor().TransformFinalBlock($plain, 0, $plain.Length)
    [IO.File]::WriteAllBytes($f.FullName + '.locked', $enc)
    Remove-Item $f.FullName -Force
    $n++
}
$aes.Dispose()
Set-Content (Join-Path '%ROOT%' '%NOTE%') 'Your files are encrypted. (DR drill)'
"locked=$n"
"""
STATE = r"""
$out = @{}
if (Test-Path '%ROOT%') { foreach ($f in Get-ChildItem '%ROOT%' -File) { $out[$f.Name] = (Get-FileHash $f.FullName -Algorithm SHA256).Hash } }
$out | ConvertTo-Json -Compress
"""
POINTS = (f"$b = Get-VBRBackup | Where-Object Name -like '{JOB}*'; "
          "\"points=$((Get-VBRRestorePoint -Backup $b | Sort-Object CreationTime | ForEach-Object { $_.Id.ToString() + '@' + $_.CreationTime.ToUniversalTime().ToString('o') }) -join ',')\"")
# What Veeam's own DeleteBackup task logged after the attack.
DELETE_LOG = r"""
$since = [DateTimeOffset]::FromUnixTimeSeconds(%SINCE%).LocalDateTime
$logs = Get-ChildItem 'C:\ProgramData\Veeam\Backup' -Recurse -Filter 'Task.DeleteBackup_*.log' | Where-Object LastWriteTime -gt $since
$lines = $logs | Select-String -Pattern 'Unable to delete \d+ immutable backup files', 'saved due to Immutability'
"refused=$(($lines | Where-Object Line -match 'Unable to delete' | ForEach-Object { ($_.Line -replace '^.*(Unable to delete \d+ immutable backup files).*$', '$1') } | Select-Object -Unique) -join ' / ')"
"saved=$(@($lines | Where-Object Line -match 'saved due to Immutability').Count)"
"""
# Runs as root on the repository: operations that would precede deleting or rewriting a file, and
# that leave it unchanged if they succeed.
ROOT_PROBE = r"""n=0; imm=0; ren=0; wr=0
while IFS= read -r -d '' f; do
  n=$((n+1))
  lsattr -- "$f" | cut -c1-22 | grep -q i && imm=$((imm+1))
  if mv -- "$f" "$f.x" 2>/dev/null; then mv -- "$f.x" "$f"; else ren=$((ren+1)); fi
  truncate -s "$(stat -c %s -- "$f")" -- "$f" 2>/dev/null || wr=$((wr+1))
done < <(find "$1" \( -name '*.vbk' -o -name '*.vib' \) -print0)
echo "files=$n"; echo "immutable=$imm"; echo "rename_eperm=$ren"; echo "write_eperm=$wr"
"""

def state(fs: Win) -> dict:
    out = fs.ps(STATE.replace("%ROOT%", ROOT))
    return json.loads(out) if out else {}


def points(bkp: Win) -> list[tuple[str, str]]:
    return [tuple(p.split("@", 1)) for p in veeam(bkp, POINTS).get("points", "").split(",") if "@" in p]


def main(report_file: str) -> int:
    d = Drill("ransomware", "Ransomware on a share, Veeam server compromised",
              f"A Finance folder on hq-fs01 (`{ROOT}`) is encrypted in place, an infected backup is taken, and the "
              "attacker, as administrator of the Veeam server, tries to delete the restore points. The hardened "
              "repository keeps them immutable; the folder is restored from the last clean point.")
    bkp, fs = Win(BKP["name"], BKP["ip"], timeout=3600), Win(FS["name"], FS["ip"], timeout=300)

    fs.ps(SEED.replace("%ROOT%", ROOT))
    original = state(fs)
    d.check(len(original) == 40, "test data seeded", f"{len(original)} files in {ROOT}")

    d.event(f"nightly backup: {JOB} (clean)")
    r = agent_backup(bkp, JOB)
    clean = (r.get("point_id", ""), r.get("point", ""))
    d.check(r.get("result") == "Success", "clean backup", f"{r.get('result')} in {r.get('seconds')} s, restore point {clean[1]}")

    t_infect = time.time()
    infected_at = datetime.datetime.now(datetime.timezone.utc)
    out = fs.ps(ENCRYPT.replace("%ROOT%", ROOT).replace("%NOTE%", NOTE))
    d.event("INFECTION: files encrypted in place and renamed, ransom note dropped")
    now = state(fs)
    locked = [n for n in now if n.endswith(".locked")]
    d.check(len(locked) == 40 and NOTE in now and not set(original) & set(now), "damage confirmed",
            f"{out.strip()}: {len(locked)} *.locked files, ransom note present, no original file left")
    d.rpo_s = age_s(clean[1], t_infect)

    d.event(f"next backup runs before anyone notices: {JOB} (infected)")
    r = agent_backup(bkp, JOB)
    d.check(r.get("result") in ("Success", "Warning"), "infected backup taken (the encrypted files are in it)",
            f"{r.get('result')} in {r.get('seconds')} s, restore point {r.get('point')}")
    before_attack = points(bkp)

    d.event("ATTACK on the backups from hq-bkp01 (attacker is its administrator)")
    t_attack = time.time()
    r = veeam(bkp, f"$rp = Get-VBRRestorePoint -Backup (Get-VBRBackup | Where-Object Name -like '{JOB}*') | Where-Object Id -eq '{clean[0]}'; "
                   "try { Remove-VBRRestorePoint -Oib $rp -Confirm:$false; \"rp=ALLOWED\" } catch { \"rp=$($_.Exception.Message -replace '\\s+', ' ')\" }; "
                   f"$b = Get-VBRBackup | Where-Object Name -like '{JOB}*'; "
                   "try { Remove-VBRBackup -Backup $b -FromDisk -Confirm:$false; \"backup=ALLOWED\" } catch { \"backup=$($_.Exception.Message -replace '\\s+', ' ')\" }")
    # Both cmdlets accept the request without an error: Veeam runs a DeleteBackup task, and that task
    # refuses the immutable files. Its log is the evidence; the restore points surviving is the outcome.
    accepted = lambda v: "accepted (no error)" if v == "ALLOWED" else f"error: {v[:160]}"  # noqa: E731
    d.event(f"attacker: Remove-VBRRestorePoint (clean point) -> {accepted(r.get('rp', '?'))}")
    d.event(f"attacker: Remove-VBRBackup -FromDisk (whole job) -> {accepted(r.get('backup', '?'))}")
    refused = {}
    for _ in range(12):
        refused = veeam(bkp, DELETE_LOG.replace("%SINCE%", str(int(t_attack))))
        if refused.get("refused"):
            break
        time.sleep(10)
    d.check(bool(refused.get("refused")), "Veeam's deletion task refused the immutable files (Task.DeleteBackup log)",
            f"{refused.get('refused', 'no refusal logged')}; {refused.get('saved', '0')} chains 'saved due to Immutability'")
    after_attack = points(bkp)
    rescanned = ""
    if not any(p[0] == clean[0] for p in after_attack):
        # The attacker may have removed the backup from Veeam's database even if the files survived:
        # rescanning the repository imports them again.
        veeam(bkp, "Rescan-VBREntity -Entity (Get-VBRBackupRepository -Name 'hq-bkr01 hardened') -Wait | Out-Null")
        after_attack, rescanned = points(bkp), " (after a rescan of the repository)"
    d.check(any(p[0] == clean[0] for p in after_attack) and len(after_attack) >= len(before_attack),
            "every restore point still in Veeam after the attack", f"{len(after_attack)}/{len(before_attack)} restore points{rescanned}")

    probe = veeam(bkp, "$c = New-Object Net.Sockets.TcpClient; "
                       f"$ok = $c.ConnectAsync('{REPO['ip']}', 22).Wait(3000) -and $c.Connected; $c.Dispose(); \"ssh=$(if ($ok) {{'open'}} else {{'closed'}})\"")
    d.check(probe.get("ssh") == "closed", "hq-bkp01 -> repository SSH (22)", probe.get("ssh", "?"))

    rc, out = ssh_key(REPO["ip"], f"sudo bash -c {shlex.quote(ROOT_PROBE)} _ {shlex.quote(REPO['path'])}")
    res = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    n = res.get("files", "0")
    d.check(rc == 0 and int(n) > 0 and res.get("immutable") == n and res.get("rename_eperm") == n and res.get("write_eperm") == n,
            "root on the repository: rename / open for writing every restore point file of the job",
            f"{n} files: immutable {res.get('immutable')}, rename refused {res.get('rename_eperm')}, write refused {res.get('write_eperm')}")

    t_declared = time.time()
    d.event("INCIDENT DECLARED: choose the last clean restore point, wipe the folder, restore")
    pts = points(bkp)
    candidates = [p for p in pts if datetime.datetime.fromisoformat(p[1].replace("Z", "+00:00")) < infected_at]
    chosen = candidates[-1] if candidates else ("", "")
    d.check(chosen[0] == clean[0], "clean point chosen: newest restore point before the infection",
            f"{chosen[1]} (skipped {len(pts) - len(candidates)} newer, infected point(s))")
    fs.ps(f"Remove-Item '{ROOT}' -Recurse -Force")
    r = veeam(bkp, f"$rp = Get-VBRRestorePoint -Backup (Get-VBRBackup | Where-Object Name -like '{JOB}*') | Where-Object Id -eq '{chosen[0]}'; "
                   "$flr = Start-VBRWindowsFileRestore -RestorePoint $rp -Reason 'DR drill: ransomware'; "
                   f"try {{ Start-VBRWindowsGuestItemRestore -FileRestore $flr -Path '{ROOT}' -RestorePolicy Overwrite | Out-Null; \"result=Success\" }} "
                   "finally { Stop-VBRWindowsFileRestore -FileRestore $flr | Out-Null }")
    restored = state(fs)
    d.rto_s = time.time() - t_declared
    d.event("data verified")
    d.check(r.get("result") == "Success", "Veeam file-level restore from the clean point", f"{len(restored)} files written")
    same = [n for n in original if restored.get(n) == original[n]]
    d.check(len(same) == len(original), "every file matches its original SHA-256", f"{len(same)}/{len(original)}")
    left = [n for n in restored if n.endswith(".locked") or n == NOTE]
    d.check(not left, "no encrypted file and no ransom note left", "none" if not left else ", ".join(left[:5]))
    d.check(d.rto_s < RTO_TARGET_S, f"RTO (declared to verified) < {RTO_TARGET_S // 60} min", f"{d.rto_s:.0f} s")
    d.notes.append(f"RTO counts from the incident being declared; between the infection and the declaration the attacker had "
                   f"{t_declared - t_infect:.0f} s, including an infected backup. RPO is the age of the clean point at the infection.")

    fs.ps(f"Remove-Item '{ROOT}' -Recurse -Force -ErrorAction SilentlyContinue")
    d.event("drill folder removed")
    return d.write(report_file)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
