#!/usr/bin/env python3
"""Storage path failover test: pull each iSCSI "cable" in turn while a node does verified I/O.
First, CHAP is proven enforced: logins with a wrong secret and without CHAP are refused.

On the first Hyper-V node, a writer writes 4 MiB blocks with write-through to the CSV LUN (the
raw volume before the cluster exists, the Cluster Shared Volume after), reads each one back
and compares its hash, for the whole test. Meanwhile the orchestrator sets link_down on the
node's iSCSI-A NIC through the Proxmox API (a pulled cable), restores it, waits for both paths
to be active/optimized again, then does the same with iSCSI-B.

Pass: no I/O error and no hash mismatch; while a fabric is down its path is not optimized and
I/O continues on the other one; both fabrics carried traffic before the first failure (round
robin); both paths are back at the end. The longest single I/O (the failover stall) is reported.

Usage: run.py <report.md>       (scripts/storage-path-test.sh)
"""
import datetime
import json
import os
import re
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import pve  # noqa: E402
from remote import Win  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = {"name": "hq-hv01", "ip": "172.16.20.31", "vmid": 301}
TARGET = "iqn.2026-11.internal.huylab.corp:hq-san01.cluster"
# CHAP is enforced, proven by refusal: a login with a wrong secret (valid length: Windows itself
# refuses a secret outside 12-16 bytes before sending it), and one without CHAP, from the
# node's own fabric-A portal. targetcli marks every session "(NOT AUTHENTICATED)" - that label
# means no MUTUAL CHAP (the target does not authenticate itself), not that the initiator skipped
# CHAP. The running sessions are not touched; an accepted login would be disconnected at once.
CHAP_PROBE = r"""
foreach ($case in @(@{ n = 'wrong-secret'; a = @{ AuthenticationType = 'ONEWAYCHAP'; ChapUsername = $env:COMPUTERNAME.ToLower(); ChapSecret = ('x' * 14) } },
                    @{ n = 'no-chap'; a = @{ AuthenticationType = 'NONE' } })) {
    $a = $case.a
    try {
        $s = Connect-IscsiTarget -NodeAddress '%TARGET%' -TargetPortalAddress 172.16.50.41 -InitiatorPortalAddress 172.16.50.31 `
            -IsMultipathEnabled $true @a -ErrorAction Stop
        Disconnect-IscsiTarget -SessionIdentifier $s.SessionIdentifier -Confirm:$false
        "$($case.n)=ACCEPTED"
    } catch { "$($case.n)=$($_.Exception.Message.Trim())" }
}
""".replace("%TARGET%", TARGET)
FABRICS = [("iSCSI-A", "net2"), ("iSCSI-B", "net3")]  # Windows adapter, Proxmox NIC
LUN_GB = 50  # the CSV LUN
CSV_PATH = r"C:\ClusterStorage\CSV"  # cluster_csv_mount (role failover_cluster)
SCHEDULE = 40  # seconds per phase: steady, A down, recover, B down, recover
DURATION = SCHEDULE * 5 + 20
# At most a Linux guest's default 30 s SCSI command timeout: a longer stall can turn a guest's
# disk read-only. Measured 34 s with the initiator's defaults, 24 s with the role's timers.
MAX_STALL_MS = 30_000

WRITER = r"""
$ErrorActionPreference = 'Stop'
# Write through the volume's GUID path: no drive letter to add or remove. Removing an access path
# at the end once blocked for 43 min (Storage Management API) while MPIO was re-adding a path.
# Once the cluster exists, the LUN is a Cluster Shared Volume: write through its path on this
# node (direct I/O over this node's own MPIO paths), not the raw volume. Tested by path: with
# ErrorActionPreference Stop, Get-ClusterSharedVolume -ErrorAction SilentlyContinue ended this
# script silently, with exit 0, in a fresh WinRM session.
if (Test-Path '%CSV%') {
    $base = '%CSV%'
} else {
    $disk = Get-Disk | Where-Object { $_.BusType -eq 'iSCSI' -and [math]::Abs($_.Size - %LUN%GB) -lt 1GB }
    $base = (Get-Partition -DiskNumber $disk.Number | Where-Object Type -eq 'Basic' | Get-Volume).Path
}
$dir = Join-Path $base "pathtest-$env:COMPUTERNAME"; [IO.Directory]::CreateDirectory($dir) | Out-Null
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$sha = [Security.Cryptography.SHA256]::Create()
$buf = New-Object byte[] (4MB); $ops = 0; $errors = @(); $max = 0; $slow = @()
$end = (Get-Date).AddSeconds(%DURATION%)
try {
    while ((Get-Date) -lt $end) {
        $rng.GetBytes($buf); $want = [BitConverter]::ToString($sha.ComputeHash($buf))
        $f = Join-Path $dir ("blk{0}.bin" -f ($ops % 8)); $t0 = Get-Date
        try {
            $fs = New-Object IO.FileStream -ArgumentList $f, ([IO.FileMode]::Create), ([IO.FileAccess]::Write), ([IO.FileShare]::None), ([int]4096), ([IO.FileOptions]::WriteThrough)
            $fs.Write($buf, 0, $buf.Length); $fs.Flush($true); $fs.Dispose()
            $got = [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($f)))
            if ($got -ne $want) { $errors += "hash mismatch on $f at op $ops" }
        } catch { $errors += "$((Get-Date).ToString('HH:mm:ss')) op ${ops}: $($_.Exception.Message)" }
        $ms = ((Get-Date) - $t0).TotalMilliseconds
        if ($ms -gt $max) { $max = $ms }
        if ($ms -gt 1000) { $slow += "$($t0.ToString('HH:mm:ss')) $([int]$ms) ms" }
        $ops++
    }
} finally {
    [IO.Directory]::Delete($dir, $true)
}
@{ ops = $ops; mib = $ops * 4; errors = $errors; max_ms = [int]$max; slow = $slow } | ConvertTo-Json -Compress
""".replace("%LUN%", str(LUN_GB)).replace("%DURATION%", str(DURATION)).replace("%CSV%", CSV_PATH)

# MPIO disks from WMI, paths from "mpclaim -s -d <n>". Not mpclaim's summary table: while a path
# changes it fails to query a disk ("QuerySingle failed ... Error 37") and leaves it out.
PATHS = r"""
$out = foreach ($i in (Get-CimInstance -Namespace root\wmi -ClassName MPIO_DISK_INFO).DriveInfo) {
    $n = $i.Name -replace '\D'
    $states = [regex]::Matches((mpclaim -s -d $n | Out-String), '\d{16} (\S+)') | ForEach-Object { $_.Groups[1].Value }
    "mpio${n}: optimized=$(@($states | Where-Object { $_ -eq 'Active/Optimized' }).Count) states=$($states -join ',')"
}
$out -join '; '
"""


def nic_set(vmid: int, net: str, value: str) -> None:
    r = pve.api("PUT", f"qemu/{vmid}/config", [(net, value)])
    if r.get("message"):
        raise RuntimeError(f"{net}: {r['message']}")


def main(report_file: str) -> int:
    node = Win(NODE["name"], NODE["ip"], timeout=DURATION + 120)
    probe = Win(NODE["name"], NODE["ip"])
    cfg = pve.api("GET", f"qemu/{NODE['vmid']}/config")["data"]
    original = {net: cfg[net] for _, net in FABRICS}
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

    last_paths = {"raw": ""}

    def optimized() -> list[int]:
        last_paths["raw"] = probe.ps(PATHS)
        return [int(x) for x in re.findall(r"optimized=(\d+)", last_paths["raw"])]

    def nic_bytes() -> dict:
        out = probe.ps("Get-NetAdapterStatistics -Name iSCSI-A, iSCSI-B | ForEach-Object { \"$($_.Name)=$($_.SentBytes + $_.ReceivedBytes)\" }")
        return {k: int(v) for k, v in (line.split("=") for line in out.splitlines())}

    chap = dict(line.split("=", 1) for line in probe.ps(CHAP_PROBE).splitlines() if "=" in line)
    record("Authentication Failure" in chap.get("wrong-secret", ""), "CHAP: a login with a wrong secret is refused",
           chap.get("wrong-secret", "?"))
    record(chap.get("no-chap", "ACCEPTED") != "ACCEPTED", "CHAP: a login without CHAP is refused", chap.get("no-chap", "?"))
    before = optimized()
    record(before == [2, 2], "before: both paths active/optimized on both LUNs", f"optimized per disk {before}")
    result = {}
    def write() -> None:
        try:
            out = node.ps(WRITER)
            result.update(json.loads(out) if out else {"errors": ["writer printed nothing"]})
        except Exception as exc:  # surface it in the report instead of losing it with the thread
            result.update({"errors": [f"writer: {str(exc)[:160]}"]})

    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    event(f"writer started: 4 MiB write-through + read-back verify, {DURATION} s")
    try:
        time.sleep(SCHEDULE / 2)
        b1 = nic_bytes()
        time.sleep(SCHEDULE / 2)
        b2 = nic_bytes()
        delta = {k: (b2[k] - b1[k]) / 2**20 for k in b2}
        record(all(v > 1 for v in delta.values()), "round robin: both fabrics carry I/O",
               ", ".join(f"{k} {v:.0f} MiB in {SCHEDULE // 2} s" for k, v in delta.items()))
        for nic, net in FABRICS:
            event(f"PULL {nic} ({net} link_down=1)")
            nic_set(NODE["vmid"], net, original[net] + ",link_down=1")
            down, pulled = [], time.time()
            while time.time() - pulled < 90:
                down = optimized()
                if down == [1, 1]:
                    break
                time.sleep(2)
            record(down == [1, 1], f"{nic} down: its path removed, one optimized path left per LUN",
                   f"after {time.time() - pulled:.0f} s" if down == [1, 1] else f"optimized per disk {down} after 90 s")
            time.sleep(max(0, SCHEDULE * 0.75 - (time.time() - pulled)))
            event(f"RESTORE {nic}")
            nic_set(NODE["vmid"], net, original[net])
            back, start = [], time.time()
            while time.time() - start < 120:
                back = optimized()
                if back == [2, 2]:
                    break
                time.sleep(3)
            record(back == [2, 2], f"{nic} back: both paths active/optimized again",
                   f"after {time.time() - start:.0f} s" if back == [2, 2] else f"after 120 s: {last_paths['raw']}")
            time.sleep(max(0, SCHEDULE * 1.25 - (time.time() - start)))
    finally:
        for net, value in original.items():
            nic_set(NODE["vmid"], net, value)  # never leave a cable pulled
    writer.join(timeout=DURATION + 180)
    event("writer finished")

    record(bool(result) and not result.get("errors"), "no I/O error, no hash mismatch",
           f"{result.get('ops', 0)} verified 4 MiB blocks ({result.get('mib', 0)} MiB)" if result and not result.get("errors")
           else "; ".join((result or {}).get("errors", ["writer did not report"]))[:200])
    stall = result.get("max_ms", 10**9) if result else 10**9
    record(stall < MAX_STALL_MS, f"longest single I/O (failover stall) < {MAX_STALL_MS // 1000} s",
           f"{result.get('max_ms', '?')} ms; >1 s: {', '.join(result.get('slow', [])) or 'none'}")
    final = optimized()
    record(final == [2, 2], "after: both paths active/optimized", f"optimized per disk {final}")

    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    passed = len(rows) - failures
    with open(report_file, "w") as fh:
        fh.write("# Storage path failover test report\n\n")
        fh.write(f"Generated by `scripts/storage-path-test.sh` on {NODE['name']}: verified 4 MiB write-through I/O "
                 f"to the {LUN_GB} GB CSV LUN over MPIO while each iSCSI fabric's NIC is unplugged in turn "
                 "(Proxmox `link_down`) and plugged back.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{passed}/{len(rows)} passed** in {time.time() - t0:.0f} s\n\n")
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
