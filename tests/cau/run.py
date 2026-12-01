#!/usr/bin/env python3
"""Cluster-Aware Updating run, measured (issue #24).

1. Before: each node's build, each guest's boot id (from its health page).
2. Probes on hq-san01 (same VLAN as the guests), one per guest, every 0.5 s until stopped: an
   ICMP echo and an HTTP GET of the guest's health page (hostname + boot id).
3. The CAU clustered role is told to run now (Invoke-CauRun -ForceSelfUpdate). It drains,
   patches, reboots and resumes one node at a time, with the pre/post health gates of role cau.
   Its progress is polled from whichever node answers (the other one may be rebooting).
4. After: the CAU report of the run (per node: result, updates installed), the nodes' builds,
   the gates log, a validation of the running cluster (every category but Storage, which would
   take the CSV offline under the guests), and the probe statistics: lost pings, the longest gap
   between replies, failed HTTP checks, and how many boot ids each guest served (1 = no reboot).

Usage: run.py <report.md>        (scripts/cau-run.sh)
"""
import datetime
import json
import os
import subprocess
import sys
import time

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from remote import Win, secrets, ssh_key  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
NODES = {"hq-hv01": "172.16.20.31", "hq-hv02": "172.16.20.32"}
CLUSTER = "hq-hvc01"
PROBE = "172.16.20.41"  # hq-san01
PORT = 8080  # hv_guest_health_port
STOP = "/tmp/cau-probe.stop"
RUN_LIMIT = 4 * 3600
MAX_HTTP_GAP = 10.0  # s without a successful HTTP check: a live migration pauses a guest briefly

# Probe loop on hq-san01: "<epoch> <ping 0|1> <http 0|1> <body>" every 0.5 s.
PROBE_SH = r"""
ip="$1"; out="/tmp/cau-probe-$ip.log"; : > "$out"
while [ ! -f {stop} ]; do
  t=$(date +%s.%N)
  p=0; ping -c1 -W1 -n "$ip" >/dev/null 2>&1 && p=1
  b=$(curl -s -m 1 "http://$ip:{port}/" | tr -d '\n'); h=0; [ -n "$b" ] && h=1
  printf '%s %s %s %s\n' "$t" "$p" "$h" "$b" >> "$out"
  sleep 0.5
done
"""


def guests() -> list[dict]:
    with open(os.path.join(ROOT, "ansible", "inventory", "group_vars", "all.yml")) as fh:
        return yaml.safe_load(fh)["cluster_guests"]


def node_ps(script: str, timeout: int = 300) -> str:
    """Run on the first node that answers; the CAU cmdlets get explicit credentials (no double hop)."""
    cred = ("$c = New-Object PSCredential('CORP\\Administrator', (ConvertTo-SecureString "
            f"'{secrets()['admin_password']}' -AsPlainText -Force)); ")
    last = None
    for name, ip in NODES.items():
        try:
            return Win(name, ip, timeout=timeout).ps(cred + script)
        except Exception as e:  # noqa: BLE001 - a rebooting node; try the other
            last = e
    raise RuntimeError(f"no node answered: {last}")


def builds() -> dict:
    out = {}
    for name, ip in NODES.items():
        out[name] = Win(name, ip).ps("$v = Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion'; "
                                     "\"$($v.CurrentBuild).$($v.UBR)\"")
    return out


def analyse(log: str) -> dict:
    rows = []
    for line in log.splitlines():
        parts = line.split(" ", 3)
        if len(parts) >= 3:
            rows.append((float(parts[0]), parts[1] == "1", parts[2] == "1", parts[3] if len(parts) > 3 else ""))
    if not rows:
        return {"checks": 0}

    def longest_gap(ok_times: list) -> float:
        times = [rows[0][0]] + ok_times + [rows[-1][0]]
        return max(b - a for a, b in zip(times, times[1:]))

    pings = [t for t, p, _, _ in rows if p]
    https = [t for t, _, h, _ in rows if h]
    boots = sorted({b.split(" ")[1] for _, _, h, b in rows if h and " " in b})
    return {"checks": len(rows), "duration": rows[-1][0] - rows[0][0],
            "ping_lost": sum(1 for r in rows if not r[1]), "ping_gap": longest_gap(pings),
            "http_failed": sum(1 for r in rows if not r[2]), "http_gap": longest_gap(https), "boot_ids": boots}


def main(report_file: str) -> int:
    rows, failures = [], 0
    started = time.time()

    def record(ok: bool, area: str, check: str, value: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, area, check, value))
        print(f"    [{'PASS' if ok else 'FAIL'}] {area}: {check} - {value}", flush=True)

    gs = guests()
    print("--- before", flush=True)
    before = builds()
    boot_before = {}
    for g in gs:
        rc, out = ssh_key(PROBE, f"curl -s -m 5 http://{g['ip']}:{PORT}/")
        boot_before[g["name"]] = out.split(" ")[1] if rc == 0 and " " in out else ""
        record(bool(boot_before[g["name"]]), g["name"], "health page answers before the run", out[:80])
    role = node_ps(f"(Get-CauClusterRole -ClusterName {CLUSTER} -Credential $c | Where-Object Name -in "
                   "'PreUpdateScript','PostUpdateScript','MaxFailedNodes' | ForEach-Object { \"$($_.Name)=$($_.Value)\" }) -join '; '")
    record("cau-pre-update.ps1" in role and "cau-post-update.ps1" in role, "cau", "CAU role with the health gates", role)

    print("--- probes", flush=True)
    ssh_key(PROBE, f"rm -f {STOP}")
    for g in gs:
        ssh_key(PROBE, f"cat > /tmp/cau-probe.sh <<'EOF'\n{PROBE_SH.replace('{stop}', STOP).replace('{port}', str(PORT))}\nEOF\n"
                       f"setsid nohup bash /tmp/cau-probe.sh {g['ip']} >/dev/null 2>&1 < /dev/null &")
    time.sleep(5)

    print("--- CAU run (self-updating role, now)", flush=True)
    t0 = time.time()
    try:
        node_ps(f"Invoke-CauRun -ClusterName {CLUSTER} -ForceSelfUpdate -Credential $c -Force | Out-Null")
        seen_running, last = False, ""
        while time.time() - t0 < RUN_LIMIT:
            time.sleep(60)
            try:
                st = node_ps(f"$r = Get-CauRun -ClusterName {CLUSTER} -Credential $c; "
                             "if ($r -eq 'RunNotInProgress' -or -not $r) { 'done' } else { "
                             "\"running: $($r.CurrentOrchestrator) $(($r.NodeStatusNotifications | Select-Object -Last 1 | "
                             "ForEach-Object { $_.Node + ' ' + $_.Status }))\" }")
            except Exception as e:  # noqa: BLE001
                st = f"poll failed: {str(e)[:80]}"
            if st != last:
                print(f"    +{(time.time() - t0) / 60:.0f} min {st}", flush=True)
                last = st
            seen_running |= st.startswith("running")
            if st == "done" and (seen_running or time.time() - t0 > 600):
                break
        run_min = (time.time() - t0) / 60
    finally:
        ssh_key(PROBE, f"touch {STOP}")
        time.sleep(3)

    print("--- after", flush=True)
    rep = json.loads(node_ps(
        f"$r = Get-CauReport -ClusterName {CLUSTER} -Last -Detailed -Credential $c; "
        "@{ status = \"$($r.ClusterResult.Status)\"; start = \"$($r.ClusterResult.StartTimestamp)\"; nodes = @($r.ClusterResult.NodeResults | "
        "ForEach-Object { @{ node = $_.Node; status = \"$($_.Status)\"; updates = @($_.UpdateResults | ForEach-Object { "
        "\"$($_.UpdateTitle) [$($_.ResultCode)]\" }) } }) } | ConvertTo-Json -Depth 5 -Compress"))
    record(rep["status"] in ("Succeeded",), "cau", "run result", f"{rep['status']} (started {rep['start']}, {run_min:.0f} min)")
    after = builds()
    for n in NODES:
        nr = next((x for x in rep["nodes"] if x["node"].lower().startswith(n)), {"status": "?", "updates": []})
        record(nr["status"] in ("Succeeded",), n, f"node result: {len(nr['updates'])} update(s)",
               f"{nr['status']}; build {before[n]} -> {after[n]}")
        for u in nr["updates"]:
            print(f"      {u}", flush=True)
    gates = node_ps("Get-Content C:\\ProgramData\\CAU\\gates.log -Tail 4 -ErrorAction SilentlyContinue")
    record("FAIL" not in gates and gates.count(" OK") >= 2, "cau", "health gates passed on each node",
           gates.replace("\r\n", " / ")[-200:])
    val = node_ps(
        "$r = Test-Cluster -Include 'Inventory','Network','System Configuration','Hyper-V Configuration' "
        "-ReportName C:\\ProgramData\\CAU\\validation-after-cau -WarningAction SilentlyContinue; "
        "$t = (Get-Content $r.FullName -Raw) -replace '<[^>]+>', ' ' -replace '\\s+', ' '; "
        "([regex]::Matches($t, '(Hyper-V Configuration|Inventory|Network|System Configuration) (Success|Warning|Failed|Canceled)') "
        "| ForEach-Object { $_.Value } | Select-Object -Unique) -join ', '", timeout=900)
    record(bool(val) and "Failed" not in val and "Canceled" not in val, "cluster",
           "validation after the run (Storage excluded: it would take the CSV offline)", val)

    for g in gs:
        rc, log = ssh_key(PROBE, f"cat /tmp/cau-probe-{g['ip']}.log")
        a = analyse(log)
        if not a.get("checks"):
            record(False, g["name"], "probe data", "none")
            continue
        record(a["boot_ids"] == [boot_before[g["name"]]], g["name"], "no reboot during the run (one boot id served)",
               f"{len(a['boot_ids'])} boot id(s)")
        record(a["http_gap"] <= MAX_HTTP_GAP, g["name"], f"HTTP never down longer than {MAX_HTTP_GAP:.0f} s",
               f"{a['checks']} checks over {a['duration'] / 60:.0f} min; {a['http_failed']} failed; longest gap {a['http_gap']:.1f} s")
        record(True, g["name"], "ping", f"{a['ping_lost']} lost of {a['checks']}; longest gap {a['ping_gap']:.1f} s")

    elapsed = time.time() - started
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    with open(report_file, "w") as fh:
        fh.write("# Cluster-Aware Updating run report\n\n")
        fh.write("Generated by `scripts/cau-run.sh` (`tests/cau/run.py`): the CAU clustered role of hq-hvc01 patches both "
                 "Hyper-V nodes one at a time (drain, patch, reboot, resume, health gates) while hq-san01 checks each guest "
                 "every 0.5 s with a ping and an HTTP request (issue #24).\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{len(rows) - failures}/{len(rows)} passed** in {elapsed / 60:.0f} min\n\n")
        fh.write("| | Area | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, area, check, value in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {area} | {check} | {str(value).replace('|', '/')} |\n")
        fh.write("\n## Updates installed (CAU report)\n\n")
        for n in rep["nodes"]:
            fh.write(f"- **{n['node']}** ({n['status']}): " + ("; ".join(n["updates"]) or "none") + "\n")
    print(f"--- {len(rows) - failures}/{len(rows)} passed in {elapsed / 60:.0f} min - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
