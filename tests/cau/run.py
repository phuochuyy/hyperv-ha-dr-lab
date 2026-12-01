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

Usage: run.py <report.md> [--analyse-only]        (scripts/cau-run.sh)
       --analyse-only: report on the last run (CAU report, probe logs left on hq-san01), run nothing
       --force-drain: drain and reboot every node even without updates (rehearsal of the
                      availability path, Invoke-CauRun -ForcePauseDrainAndReboot)
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from remote import Win, ssh_key  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
NODES = {"hq-hv01": "172.16.20.31", "hq-hv02": "172.16.20.32"}
CLUSTER = "hq-hvc01"
PROBE = "172.16.20.41"  # hq-san01
PORT = 8080  # hv_guest_health_port
STOP = "/tmp/cau-probe.stop"
RUN_LIMIT = 4 * 3600
# Rehearsal: how long a node stays drained before its reboot - what the patch run measured for
# the install (hq-hv01 4 min 27 s, hq-hv02 4 min 34 s), so both guests share one node as long.
DRAIN_HOLD = 270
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
    """Run on the first node that answers (the other one may be rebooting).

    No -Credential for the CAU cmdlets: with it, CAU starts an internal PowerShell process as that
    user, which a WinRM (network) logon may not do - "Could not initialize internal Windows
    PowerShell ... Access is denied" (measured). The session's own identity is enough.
    """
    errors = []
    for name, ip in NODES.items():
        try:
            return Win(name, ip, timeout=timeout).ps(script)
        except Exception as e:  # noqa: BLE001 - a rebooting node; try the other
            errors.append(f"{name}: {str(e)[-300:]}")
    raise RuntimeError("no node answered: " + " | ".join(errors))


def become_ps(script: str, timeout: int = 1800) -> str:
    """PowerShell on the first node that answers, through Ansible with become (runas): a logon WITH
    credentials. Get-CauReport and a multi-node Test-Cluster reach the other node and return
    nothing or fail from a plain WinRM/NTLM session (double hop, measured). The script's output
    goes to a file on the node, read back over plain WinRM (a local file: no hop)."""
    out_file = "C:\\ProgramData\\CAU\\harness-out.txt"
    wrapped = f"& {{\n{script}\n}} | Out-String -Width 4096 | Set-Content -Path '{out_file}' -Encoding UTF8"
    with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False) as fh:
        fh.write(wrapped)
    env = dict(os.environ, ANSIBLE_CONFIG=os.path.join(ROOT, "ansible", "ansible.cfg"))
    errors = []
    try:
        for name, ip in NODES.items():
            r = subprocess.run(["ansible", "-i", "inventory", name, "-b", "-m", "ansible.windows.win_powershell",
                                "-a", f"script={{{{ lookup('file', '{fh.name}') }}}}"],
                               cwd=os.path.join(ROOT, "ansible"), env=env, capture_output=True, text=True, timeout=timeout)
            if r.returncode == 0:
                return Win(name, ip).ps(f"Get-Content -Raw -Path '{out_file}'").strip()
            errors.append(f"{name}: {r.stdout[-300:]}")
        raise RuntimeError("no node ran the script: " + " | ".join(errors))
    finally:
        os.unlink(fh.name)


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


def cau_report(record) -> dict:
    """The last Updating Run from CAU's own report. A node that was not drained means nothing was
    measured for it (CAU skips a node with no applicable update)."""
    rep = json.loads(become_ps(
        f"$r = Get-CauReport -ClusterName {CLUSTER} -Last -Detailed\n"
        "@{ status = \"$($r.ClusterResult.Status)\"; start = \"$($r.ClusterResult.StartTimestamp)\";\n"
        "   duration = \"$($r.ClusterResult.RunDuration)\"; nodes = @($r.ClusterResult.NodeResults | ForEach-Object {\n"
        "   @{ node = \"$($_.Node)\"; status = \"$($_.Status)\"; ok = $_.NumberOfSucceededUpdates; failed = $_.NumberOfFailedUpdates;\n"
        "      before = ($_.OSBuildBeforeUpdate -replace ';UBR:', '.' -replace '^(\\d+)\\.\\d+\\.', '$1.');\n"
        "      after = ($_.OSBuildAfterUpdate -replace ';UBR:', '.' -replace '^(\\d+)\\.\\d+\\.', '$1.');\n"
        "      suspended = \"$($_.NodeSuspendedDuration)\"; boot = \"$($_.NodeRebootResult.BootType)\";\n"
        "      updates = @($_.InstallResults | ForEach-Object { \"$($_.UpdateTitle) [$($_.UpdateResultCode)]\" }) } }) } |\n"
        "ConvertTo-Json -Depth 5 -Compress"))
    record(rep["status"] == "Succeeded", "cau", "Updating Run result",
           f"{rep['status']}, started {rep['start']} UTC, took {rep['duration'].split('.')[0]}")
    for n in NODES:
        nr = next((x for x in rep["nodes"] if x["node"].lower() == n), None)
        if not nr:
            record(False, n, "node in the CAU report", "missing")
            continue
        drained = nr["suspended"] not in ("", "00:00:00") and not nr["suspended"].startswith("00:00:00")
        record(nr["status"] == "Succeeded" and not nr["failed"] and drained, n,
               f"patched: {nr['ok']} update(s), {nr['failed']} failed" + ("" if drained else " - NOT drained: nothing measured"),
               f"build {nr['before']} -> {nr['after']}; suspended (drained) {nr['suspended'].split('.')[0]}; {nr['boot']}")
    return rep


class _Done(Exception):
    """The rehearsal's drain cycles are over: stop the probes, go on with the checks."""


def drain_cycle(node: str) -> dict:
    """What CAU does to a node, without an update to install: pre gate, drain (live-migrate its
    guests away), stay drained for DRAIN_HOLD (the install), reboot, resume with immediate
    failback, post gate. CAU itself skips a node that
    has nothing to install - even with -ForcePauseDrainAndReboot (measured: suspended 0, NoReboot)."""
    other = next(n for n in NODES if n != node)
    me, peer = Win(node, NODES[node], timeout=900), Win(other, NODES[other], timeout=900)
    me.ps("& C:\\ProgramData\\CAU\\cau-pre-update.ps1")
    t0 = time.time()
    peer.ps(f"Suspend-ClusterNode -Name {node} -Drain -Wait | Out-Null; "
            f"if (@(Get-ClusterGroup | Where-Object {{ $_.GroupType -eq 'VirtualMachine' -and $_.OwnerNode.Name -eq '{node}' }})) "
            f"{{ throw 'guests still on {node}' }}")
    drained = time.time() - t0
    time.sleep(DRAIN_HOLD)  # the install time of a patch run: both guests on the peer meanwhile
    boot = me.ps("(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o')")
    me.ps("shutdown.exe /r /t 3 /d p:2:17 /c 'CAU rehearsal: drained node reboot (issue 24)'")
    while True:
        time.sleep(15)
        try:
            if Win(node, NODES[node]).ps("(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o')") != boot:
                break
        except Exception:  # noqa: BLE001 - rebooting
            pass
        if time.time() - t0 > 1800:
            raise RuntimeError(f"{node} did not come back")
    while peer.ps(f"(Get-ClusterNode -Name {node}).State") not in ("Paused", "Up"):
        time.sleep(10)
    rebooted = time.time() - t0
    peer.ps(f"Resume-ClusterNode -Name {node} -Failback Immediate | Out-Null")
    Win(node, NODES[node], timeout=900).ps("& C:\\ProgramData\\CAU\\cau-post-update.ps1")
    return {"drain": drained, "back": rebooted, "total": time.time() - t0}


def main(report_file: str, analyse_only: bool = False, force_drain: bool = False) -> int:
    rows, failures = [], 0
    started = time.time()

    def record(ok: bool, area: str, check: str, value: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, area, check, value))
        print(f"    [{'PASS' if ok else 'FAIL'}] {area}: {check} - {value}", flush=True)

    gs = guests()
    if not analyse_only:
        print("--- before", flush=True)
        for g in gs:
            rc, out = ssh_key(PROBE, f"curl -s -m 5 http://{g['ip']}:{PORT}/")
            record(rc == 0 and " " in out, g["name"], "health page answers before the run", out[:80])
        role = node_ps(f"(Get-CauClusterRole -ClusterName {CLUSTER} | Where-Object Name -in "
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
            if force_drain:
                for n in NODES:
                    c = drain_cycle(n)
                    record(True, n, "drained, rebooted, resumed with failback; gates OK",
                           f"drain {c['drain']:.0f} s, held {DRAIN_HOLD} s, back in the cluster after {c['back']:.0f} s, "
                           f"cycle {c['total'] / 60:.1f} min")
                raise _Done
            # Triggered by the operator playbook (become: credentials for the node validation).
            trig = subprocess.run([os.path.join(ROOT, "scripts", "ansible.sh"), "playbooks/cau-run.yml"],
                                  capture_output=True, text=True, timeout=900)
            if trig.returncode:
                raise RuntimeError(f"playbooks/cau-run.yml failed: {trig.stdout[-800:]}")
            seen_running, last = False, ""
            while time.time() - t0 < RUN_LIMIT:
                time.sleep(60)
                try:
                    st = node_ps(f"$r = Get-CauRun -ClusterName {CLUSTER} -WarningAction SilentlyContinue; "
                                 "if ($r -eq 'RunNotInProgress' -or -not $r) { 'done' } else { "
                                 "\"running: orchestrated from $($r.CurrentOrchestrator)\" }")
                except Exception as e:  # noqa: BLE001
                    st = f"poll failed: {str(e)[:80]}"
                if st != last:
                    print(f"    +{(time.time() - t0) / 60:.0f} min {st}", flush=True)
                    last = st
                seen_running |= st.startswith("running")
                if st == "done" and (seen_running or time.time() - t0 > 600):
                    break
        except _Done:
            pass
        finally:
            ssh_key(PROBE, f"touch {STOP}")
            time.sleep(3)

    print("--- after", flush=True)
    rep = {"nodes": []}
    if not force_drain:
        rep = cau_report(record)
        if not analyse_only:
            # -ForceSelfUpdate replaced the role's monthly trigger with RunOnce (measured): restore it.
            r = subprocess.run([os.path.join(ROOT, "scripts", "ansible.sh"), "playbooks/cau.yml"],
                               capture_output=True, text=True, timeout=1800)
            sched = node_ps(f"(Get-CauClusterRole -ClusterName {CLUSTER} | Where-Object Name -in 'DaysOfWeek','WeeksOfMonth',"
                            "'MaxRetriesPerNode' | ForEach-Object { \"$($_.Name)=$($_.Value)\" }) -join '; '")
            record(r.returncode == 0 and "DaysOfWeek=Tuesday" in sched, "cau",
                   "monthly schedule restored after the forced run (playbooks/cau.yml)", sched)
    for n, ip in NODES.items():
        gates = Win(n, ip).ps("Get-Content C:\\ProgramData\\CAU\\gates.log -Tail 2 -ErrorAction SilentlyContinue")
        last2 = [x for x in gates.splitlines() if x.strip()][-2:]
        record(len(last2) == 2 and all(x.split()[1] in ("pre", "post") and x.rstrip().endswith("OK") for x in last2), n,
               "health gates before and after its update", " / ".join(x.split(" ", 1)[1] for x in last2))
    val = become_ps(
        "$r = Test-Cluster -Include 'Inventory','Network','System Configuration','Hyper-V Configuration' "
        "-ReportName C:\\ProgramData\\CAU\\validation-after-cau -WarningAction SilentlyContinue\n"
        "$t = (Get-Content $r.FullName -Raw) -replace '<[^>]+>', ' ' -replace '\\s+', ' '\n"
        "([regex]::Matches($t, '(Hyper-V Configuration|Inventory|Network|System Configuration) (Success|Warning|Failed|Canceled)') "
        "| ForEach-Object { $_.Value } | Select-Object -Unique) -join ', '")
    record(bool(val) and "Failed" not in val and "Canceled" not in val, "cluster",
           "validation after the run (Storage excluded: it would take the CSV offline)", val)

    for g in gs:
        rc, log = ssh_key(PROBE, f"cat /tmp/cau-probe-{g['ip']}.log")
        a = analyse(log)
        if not a.get("checks"):
            record(False, g["name"], "probe data", "none")
            continue
        record(len(a["boot_ids"]) == 1, g["name"], "no reboot during the run (one boot id served)",
               f"{len(a['boot_ids'])} boot id(s): {', '.join(b[:8] for b in a['boot_ids'])}")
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
        mode = ("analysis of the last run" if analyse_only else
                "rehearsal: every node drained and rebooted, updates or not" if force_drain else "patch run")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}` - {mode}\n")
        fh.write(f"- Result: **{len(rows) - failures}/{len(rows)} passed** in {elapsed / 60:.0f} min\n\n")
        fh.write("| | Area | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, area, check, value in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {area} | {check} | {str(value).replace('|', '/')} |\n")
        if rep["nodes"]:  # a CAU run (the rehearsal installs nothing)
            fh.write("\n## Updates installed (CAU report)\n\n")
            for n in rep["nodes"]:
                fh.write(f"- **{n['node']}** ({n['status']}): " + ("; ".join(n["updates"]) or "none") + "\n")
    print(f"--- {len(rows) - failures}/{len(rows)} passed in {elapsed / 60:.0f} min - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    sys.exit(main(args[0], analyse_only="--analyse-only" in sys.argv, force_drain="--force-drain" in sys.argv))
