#!/usr/bin/env python3
"""DR drill - deleted files: a user deletes a folder from a share; restore it from backup.

1. Seed a project folder on hq-fs01's IT share:
   - subfolders and files of different sizes;
   - one subfolder with its own (non-inherited) permissions.
   Record every file's SHA-256 and every folder's NTFS security descriptor.
2. The nightly backup runs: the agent job of hq-fs01 creates restore point P.
3. Work continues after the backup: a new file is written. It is in no restore point.
4. Failure: the folder is deleted (Remove-Item -Recurse, the way Explorer's Shift+Delete would).
5. Restore the folder from P with Veeam file-level restore to its original location.
6. Verify:
   - every file's hash matches;
   - every folder's security descriptor matches (permissions come back, not just the data);
   - the post-backup file is gone. That loss is the RPO, the age of P at the time of the deletion.

RTO: from the deletion to the folder verified as restored.

Usage: deleted_files.py <report.md>       (scripts/dr-drill.sh files)
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from drill import BKP, Drill, age_s, agent_backup, veeam  # noqa: E402
from remote import Win  # noqa: E402

FS = {"name": "hq-fs01", "ip": "172.16.20.21"}
JOB = "AGENT hq-fs01"
ROOT = r"D:\Shares\IT\dr-drill-project"
LATE = ROOT + r"\written-after-backup.txt"
RTO_TARGET_S = 15 * 60  # a single folder, the users are waiting

# Seed: 3 subfolders x 8 files, 1 KB to 2 MB of random bytes; 'restricted' gets explicit rights
# (IT read-write only, no inheritance), the way a confidential subfolder is usually set up.
SEED = r"""
$ErrorActionPreference = 'Stop'
$root = '%ROOT%'
if (Test-Path $root) { Remove-Item $root -Recurse -Force }
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
foreach ($d in 'design', 'reports', 'restricted') {
    $dir = New-Item -ItemType Directory -Force (Join-Path $root $d)
    foreach ($i in 1..8) {
        $buf = New-Object byte[] ([int](1KB * [math]::Pow(2, $i + 2)))  # 8 KB .. 1 MB
        $rng.GetBytes($buf)
        [IO.File]::WriteAllBytes((Join-Path $dir "$d-$i.bin"), $buf)
    }
}
$acl = Get-Acl (Join-Path $root 'restricted')
$acl.SetAccessRuleProtection($true, $false)
foreach ($id in 'NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators') {
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($id, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
}
$acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule('CORP\DL-FS-IT-RW', 'Modify', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
Set-Acl (Join-Path $root 'restricted') $acl
"""
# State of the tree: relative path -> SHA-256 for files, -> SDDL for folders.
STATE = r"""
$root = '%ROOT%'
$out = @{}
if (Test-Path $root) {
    $out['.'] = (Get-Acl $root).Sddl
    foreach ($i in Get-ChildItem $root -Recurse -Force) {
        $rel = $i.FullName.Substring($root.Length + 1)
        $out[$rel] = if ($i.PSIsContainer) { (Get-Acl $i.FullName).Sddl } else { (Get-FileHash $i.FullName -Algorithm SHA256).Hash }
    }
}
$out | ConvertTo-Json -Compress
"""


def state(fs: Win) -> dict:
    out = fs.ps(STATE.replace("%ROOT%", ROOT))
    return json.loads(out) if out else {}


def main(report_file: str) -> int:
    d = Drill("files", "Deleted files on a share",
              f"A user deletes a project folder (`{ROOT}`, 24 files and 3 subfolders, one with its own "
              f"permissions) from hq-fs01. It is restored from the Veeam Agent backup to its original location "
              "with file-level restore; data and NTFS permissions are compared with the state before the deletion.")
    bkp, fs = Win(BKP["name"], BKP["ip"], timeout=3600), Win(FS["name"], FS["ip"], timeout=300)

    fs.ps(SEED.replace("%ROOT%", ROOT))
    before = state(fs)
    files = sorted(k for k, v in before.items() if len(v) == 64)
    d.check(len(files) == 24 and before.get("restricted", "").startswith("O:") and "P" in before["restricted"].split("D:")[1][:2],
            "project folder seeded", f"{len(files)} files, {len(before) - len(files)} folders; 'restricted' has protected (non-inherited) permissions")

    d.event(f"nightly backup: {JOB}")
    r = agent_backup(bkp, JOB)
    d.check(r.get("result") == "Success", f"backup job '{JOB}'", f"{r.get('result')} in {r.get('seconds')} s, restore point {r.get('point')}")

    fs.ps(f"Set-Content -Path '{LATE}' -Value 'written after the last backup'")
    d.event("work continues: a file is written after the backup")

    fs.ps(f"Remove-Item '{ROOT}' -Recurse -Force")
    t_fail = time.time()
    d.event(f"FAILURE: folder deleted ({ROOT})")
    d.check(not state(fs), "damage confirmed", "folder absent")
    d.rpo_s = age_s(r["point"], t_fail)

    d.event("file-level restore of the folder from the last restore point, original location")
    r = veeam(bkp, f"$rp = Get-VBRRestorePoint -Backup (Get-VBRBackup | Where-Object Name -like '{JOB}*') | Sort-Object CreationTime | Select-Object -Last 1; "
                   "\"point=$($rp.CreationTime.ToUniversalTime().ToString('o'))\"; "
                   "$flr = Start-VBRWindowsFileRestore -RestorePoint $rp -Reason 'DR drill: deleted files'; "
                   f"try {{ Start-VBRWindowsGuestItemRestore -FileRestore $flr -Path '{ROOT}' -RestorePolicy Overwrite | Out-Null; \"result=Success\" }} "
                   "finally { Stop-VBRWindowsFileRestore -FileRestore $flr | Out-Null }")
    after = state(fs)
    d.rto_s = time.time() - t_fail
    d.event("folder verified")
    d.check(r.get("result") == "Success", "Veeam file-level restore", f"from restore point {r.get('point')}")

    late = LATE[len(ROOT) + 1:]
    same = [f for f in files if after.get(f) == before[f]]
    d.check(len(same) == len(files), "every file restored, SHA-256 matches", f"{len(same)}/{len(files)} files identical")
    folders = [k for k, v in before.items() if len(v) != 64]
    acl_same = [k for k in folders if after.get(k) == before[k]]
    d.check(len(acl_same) == len(folders), "NTFS permissions restored (security descriptor of every folder)",
            f"{len(acl_same)}/{len(folders)} SDDL identical, 'restricted' still protected" if len(acl_same) == len(folders)
            else f"differ: {sorted(set(folders) - set(acl_same))}")
    d.check(late not in after, "the file written after the backup is lost (inside the RPO window)",
            f"'{late}' absent - {d.rpo_s:.0f} s of work lost")
    d.check(d.rto_s < RTO_TARGET_S, f"RTO < {RTO_TARGET_S // 60} min", f"{d.rto_s:.0f} s")
    d.notes.append(f"RPO here is the age of the last restore point when the folder was deleted. With the daily "
                   f"job the worst case is 24 h; Windows Previous Versions on the share would narrow it for this kind of loss.")

    fs.ps(f"Remove-Item '{ROOT}' -Recurse -Force -ErrorAction SilentlyContinue")
    d.event("drill folder removed")
    return d.write(report_file)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
