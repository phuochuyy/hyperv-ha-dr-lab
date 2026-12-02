#!/usr/bin/env python3
"""Hardened repository test: what can a compromised Veeam server, or any other host, do to it?

Runs for each hardened repository whose VM is running: hq-bkr01 (primary) and br-bkr01 (the
off-site copy at Branch, issue #25). Probes it from:
- hq-bkp01, the Veeam server, playing the attacker who owns it;
- hq-san01, an ordinary server at HQ (on the same VLAN as hq-bkr01; across the WAN from br-bkr01);
- for br-bkr01, hq-bkr01 as well: the copy job's source Data Mover may send data, nothing else;
- the admin host.

Then it reads the repository's own state, and Veeam's view of it. Nothing is changed. The
immutability of real restore points is proven by the ransomware drill (issue #9).

Pass: Veeam's ports are open only to the hosts that use them; no time-shift lock and every backup
file immutable (issue #29); the hypervisor's guest agent cannot run commands or touch files; there is no SSH path for the
single-use account or root, and the Veeam server has no SSH at all; the account has no sudo and
a locked password; Veeam stores no credentials for the repository; immutability is on for the
designed period; the clock is in step with the firewall.

Usage: hardening.py <report.md>       (scripts/backup-hardening-test.sh)
"""
import datetime
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import pve  # noqa: E402
import repo_lock  # noqa: E402
from remote import Win, secrets, ssh_key, ssh_password  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DOMAIN = "corp.huylab.internal"
# Each repository: its name in Veeam, immutability period, and (off-site) the hosts that may only
# send data to it. IP, VMID and NTP source come from tests/lib/repo_lock.py.
REPOS = [
    {"name": "hq-bkr01", "veeam": "hq-bkr01 hardened", "days": 7, "data_only": []},
    {"name": "br-bkr01", "veeam": "br-bkr01 off-site", "days": 14,
     "data_only": [{"name": "hq-bkr01", "ip": "172.16.20.52"}]},  # the copy job's source Data Mover
]
VEEAM = {"name": "hq-bkp01", "ip": "172.16.20.51"}
OTHER = {"name": "hq-san01", "ip": "172.16.20.41"}  # at HQ on VLAN 20, not a backup host
USER = "veeamrepo"
PWSH = r"C:\Program Files\PowerShell\7\pwsh.exe"

# Windows: TCP connect with a 3 s timeout, one line per port: open, refused (reached, nothing
# listening) or filtered (no answer). A refused connect throws from Wait(): caught per port, so a
# port never inherits the previous port's result.
WIN_PROBE = r"""
foreach ($p in %PORTS%) {
    $c = New-Object Net.Sockets.TcpClient
    try { $r = if ($c.ConnectAsync('%IP%', $p).Wait(3000) -and $c.Connected) { 'open' } else { 'filtered' } }
    catch { $r = if ("$($_.Exception.InnerException)" -match 'refused|actively') { 'refused' } else { 'filtered' } }
    $c.Dispose(); "$p=$r"
}
"""
VEEAM_VIEW = r"""
& '%PWSH%' -NoProfile -Command {
    $ErrorActionPreference = 'Stop'
    Import-Module Veeam.Backup.PowerShell -WarningAction SilentlyContinue
    Connect-VBRServer -Server localhost -ForceAcceptTlsCertificate
    $r = Get-VBRBackupRepository -Name '%REPO%'; $i = $r.GetImmutabilitySettings()
    "hardened=$($r.IsLinuxHardened)"; "immutable=$($i.IsEnabled)"; "days=$($i.IntervalDays)"
    "creds=$((Get-VBRServer -Type Linux -Name '%FQDN%').Info.CredsId)"
    "stored=$(@(Get-VBRCredentials | Where-Object UserName -match '%USER%').Count)"
}
""".replace("%PWSH%", PWSH).replace("%USER%", USER)


def win_ports(win: Win, target: str, ports: list[int]) -> dict:
    out = win.ps(WIN_PROBE.replace("%PORTS%", ",".join(map(str, ports))).replace("%IP%", target))
    return dict(line.split("=") for line in out.splitlines())


def linux_ports(ip: str, target: str, ports: list[int]) -> dict:
    """open; refused - reached, nothing listening (Veeam's data ports listen only during a job);
    filtered - no answer before the timeout (the firewalls drop, they never reject)."""
    script = "; ".join(f"r=$(timeout 3 bash -c '</dev/tcp/{target}/{p}' 2>&1); rc=$?; "
                       f"if [ $rc = 0 ]; then echo {p}=open; elif echo \"$r\" | grep -q refused; then echo {p}=refused; "
                       f"else echo {p}=filtered; fi" for p in ports)
    return dict(line.split("=") for line in ssh_key(ip, script)[1].splitlines() if "=" in line)


def check_repo(repo: dict, veeam: Win, record) -> None:
    name, lk_cfg = repo["name"], repo_lock.REPOS[repo["name"]]
    ip, vmid, ntp = lk_cfg["ip"], lk_cfg["vmid"], lk_cfg["ntp"]
    p = win_ports(veeam, ip, [22, 6160, 6162, 2500])
    record(p["22"] == "filtered", "Veeam server: no SSH to the repository (a stolen Veeam server cannot log on)", f"22 {p['22']}")
    # 2500: reached (open during a job, refused when idle), not dropped.
    record(p["6160"] == p["6162"] == "open" and p["2500"] in ("open", "refused"),
           "Veeam server: Installer, Data Mover and data ports reachable",
           f"6160 {p['6160']}, 6162 {p['6162']}, 2500 {p['2500']}")
    for src in repo["data_only"]:
        p = linux_ports(src["ip"], ip, [22, 6160, 6162, 2500])
        # The data port is reached (open during a copy, refused when idle); everything else is dropped.
        record(p["2500"] in ("open", "refused") and p["22"] == p["6160"] == p["6162"] == "filtered",
               f"{src['name']} (copy source Data Mover): data port only", ", ".join(f"{k} {v}" for k, v in p.items()))

    p = linux_ports(OTHER["ip"], ip, [22, 6160, 6162, 2500])
    record(set(p.values()) == {"filtered"}, f"{OTHER['name']} (not a backup host): every port dropped",
           ", ".join(f"{k} {v}" for k, v in p.items()))

    rc, out = ssh_password(ip, USER, secrets()["veeam_repo_password"], "id")
    record(rc != 0 and "denied" in out.lower(), f"admin host: SSH as {USER} with its password refused", out[-80:])
    rc, out = ssh_key(ip, "id", user="root")
    record(rc != 0 and "denied" in out.lower(), "admin host: SSH as root with the lab key refused", out[-80:])

    def on_repo(command: str) -> str:
        return ssh_key(ip, command)[1]

    out = on_repo(f"sudo -l -U {USER}")
    record("is not allowed to run sudo" in out, f"{USER}: no sudo", " ".join(out.split())[:90])
    out = on_repo(f"sudo passwd --status {USER}")
    record(out.split()[1:2] == ["L"], f"{USER}: password locked", out)
    out = on_repo("systemctl is-active veeamtransport veeamimmurepo")
    record(out.split() == ["active", "active"], "Veeam Data Mover and Immutability services running",
           f"veeamtransport, veeamimmurepo: {', '.join(out.split())}")
    out = on_repo("xfs_info /mnt/veeamrepo")
    record("reflink=1" in out, "XFS with reflink (fast clone)", " ".join(re.findall(r"(?:reflink|crc)=\d", out)))
    out = on_repo("sudo nft list chain inet filter input")
    record("policy drop" in out, "firewall: default drop", "policy drop" if "policy drop" in out else out[:80])
    out = on_repo(repo_lock.sntp(ntp))
    offset = float(out.splitlines()[-1])
    record(abs(offset) < 1, f"clock in step with its site firewall's NTP {ntp} (immutability expiry)", f"offset {offset:+.3f} s")
    # Issue #29: the time-shift lock turns new backups mutable while the jobs only warn.
    lk = repo_lock.state(name)
    record(not lk.get("lock"), "no time-shift lock (immutability changes allowed)",
           f"retainLock {'PRESENT' if lk.get('lock') else 'absent'}")
    record(lk["used"] < 0.9, f"time-shift budget below 90% (lock at {repo_lock.LIMIT} s of clock jumps)",
           f"moveTime {lk['move']} s = {100 * lk['used']:.0f}%")
    record(lk.get("files", 0) > 0 and lk.get("mutable") == 0, "every backup file immutable (chattr +i)",
           f"{lk.get('mutable')} mutable of {lk.get('files')}")
    # The hypervisor's guest agent: no root command or file access, but still a clean shutdown.
    ex = str(pve.api("POST", f"qemu/{vmid}/agent/exec", [("command", "id")]))
    ping = pve.api("POST", f"qemu/{vmid}/agent/ping").get("data") is not None
    record("has been disabled" in ex and ping, "hypervisor guest agent: exec refused, ping (shutdown path) kept",
           ("exec disabled" if "has been disabled" in ex else ex[:60]) + f", ping {'ok' if ping else 'FAILED'}")

    view = VEEAM_VIEW.replace("%REPO%", repo["veeam"]).replace("%FQDN%", f"{name}.{DOMAIN}")
    v = dict(line.split("=", 1) for line in veeam.ps(view).splitlines() if "=" in line)
    record(v.get("hardened") == "True", "Veeam: repository is a hardened repository", f"IsLinuxHardened {v.get('hardened')}")
    record(v.get("immutable") == "True" and v.get("days") == str(repo["days"]),
           f"Veeam: immutability on, {repo['days']} days", f"enabled {v.get('immutable')}, {v.get('days')} days")
    record(set(v.get("creds", "x").replace("-", "")) == {"0"} and v.get("stored") == "0",
           "Veeam: no credentials stored for the repository (single-use)",
           f"CredsId {v.get('creds')}, saved credentials for {USER}: {v.get('stored')}")


def main(report_file: str) -> int:
    sections, failures, total = [], 0, 0
    t0 = time.time()
    veeam = Win(VEEAM["name"], VEEAM["ip"])
    for repo in REPOS:
        if not repo_lock.running(repo["name"]):
            print(f"--- {repo['name']}: VM not running - skipped")
            sections.append((repo, None))
            continue
        print(f"--- {repo['name']} ({repo['veeam']})", flush=True)
        rows = []

        def record(ok: bool, check: str, observed: str) -> None:
            rows.append((ok, check, observed))
            print(f"    [{'PASS' if ok else 'FAIL'}] {check} - {observed}", flush=True)

        check_repo(repo, veeam, record)
        sections.append((repo, rows))
        failures += sum(not ok for ok, _, _ in rows)
        total += len(rows)

    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    passed = total - failures
    with open(report_file, "w") as fh:
        fh.write("# Hardened repository test report\n\n")
        fh.write("Generated by `scripts/backup-hardening-test.sh`: probes each hardened repository from the Veeam "
                 f"server ({VEEAM['name']}, as an attacker who owns it), from another server ({OTHER['name']}), from the "
                 "copy job's source repository where one only sends data, and from the admin host, then reads the "
                 "repository's state and Veeam's view of it. Read-only.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{passed}/{total} passed** in {time.time() - t0:.0f} s\n")
        for repo, rows in sections:
            fh.write(f"\n## {repo['name']} - {repo['veeam']}, immutable {repo['days']} days\n\n")
            if rows is None:
                fh.write("Not tested: VM not running in this RAM profile.\n")
                continue
            fh.write("| | Check | Observed |\n| --- | --- | --- |\n")
            for ok, check, observed in rows:
                fh.write(f"| {'✅' if ok else '❌'} | {check} | {' '.join(observed.replace('|', '/').split())} |\n")
    print(f"--- {passed}/{total} passed - report: {report_file}")
    return 1 if failures or not total else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
