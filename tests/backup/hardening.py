#!/usr/bin/env python3
"""Hardened repository test: what can a compromised Veeam server, or any other host, do to it?

Probes hq-bkr01 from three places:
- hq-bkp01, the Veeam server, playing the attacker who owns it;
- hq-san01, an ordinary server on the same VLAN;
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
REPO = {"name": "hq-bkr01", "ip": "172.16.20.52", "fqdn": "hq-bkr01.corp.huylab.internal"}
VEEAM = {"name": "hq-bkp01", "ip": "172.16.20.51"}
OTHER = {"name": "hq-san01", "ip": "172.16.20.41"}  # on VLAN 20, not a backup host
NTP = "172.16.20.1"  # hq-fw01
REPO_NAME, IMMUTABLE_DAYS, USER = "hq-bkr01 hardened", 7, "veeamrepo"
PWSH = r"C:\Program Files\PowerShell\7\pwsh.exe"

# Windows: TCP connect with a 3 s timeout, one line per port.
WIN_PROBE = r"""
foreach ($p in %PORTS%) {
    $c = New-Object Net.Sockets.TcpClient
    $ok = $c.ConnectAsync('%IP%', $p).Wait(3000) -and $c.Connected
    $c.Dispose(); "$p=$(if ($ok) { 'open' } else { 'closed' })"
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
""".replace("%PWSH%", PWSH).replace("%REPO%", REPO_NAME).replace("%FQDN%", REPO["fqdn"]).replace("%USER%", USER)
SNTP = ("python3 -c 'import socket,struct,time; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.settimeout(3); "
        f"t0=time.time(); s.sendto(b\"\\x1b\"+47*b\"\\0\",(\"{NTP}\",123)); d=s.recv(48); t1=time.time(); "
        "a,b=struct.unpack(\"!II\",d[40:48]); print(round(a-2208988800+b/2**32-(t0+t1)/2,3))'")


def win_ports(win: Win, ports: list[int]) -> dict:
    out = win.ps(WIN_PROBE.replace("%PORTS%", ",".join(map(str, ports))).replace("%IP%", REPO["ip"]))
    return dict(line.split("=") for line in out.splitlines())


def linux_ports(ip: str, ports: list[int]) -> dict:
    script = "; ".join(f"timeout 3 bash -c '</dev/tcp/{REPO['ip']}/{p}' 2>/dev/null && echo {p}=open || echo {p}=closed"
                       for p in ports)
    return dict(line.split("=") for line in ssh_key(ip, script)[1].splitlines())


def main(report_file: str) -> int:
    rows, failures = [], 0
    t0 = time.time()

    def record(ok: bool, check: str, observed: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, check, observed))
        print(f"    [{'PASS' if ok else 'FAIL'}] {check} - {observed}", flush=True)

    veeam = Win(VEEAM["name"], VEEAM["ip"])
    p = win_ports(veeam, [22, 6160, 6162, 2500])
    record(p["22"] == "closed", "Veeam server: no SSH to the repository (a stolen Veeam server cannot log on)", f"22 {p['22']}")
    record(p["6160"] == p["6162"] == p["2500"] == "open", "Veeam server: Installer, Data Mover and data ports open",
           f"6160 {p['6160']}, 6162 {p['6162']}, 2500 {p['2500']}")

    p = linux_ports(OTHER["ip"], [22, 6160, 6162, 2500])
    record(set(p.values()) == {"closed"}, f"{OTHER['name']} (not a backup host): every port closed",
           ", ".join(f"{k} {v}" for k, v in p.items()))

    rc, out = ssh_password(REPO["ip"], USER, secrets()["veeam_repo_password"], "id")
    record(rc != 0 and "denied" in out.lower(), f"admin host: SSH as {USER} with its password refused", out[-80:])
    rc, out = ssh_key(REPO["ip"], "id", user="root")
    record(rc != 0 and "denied" in out.lower(), "admin host: SSH as root with the lab key refused", out[-80:])

    def on_repo(command: str) -> str:
        return ssh_key(REPO["ip"], command)[1]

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
    out = on_repo(SNTP)
    offset = float(out.splitlines()[-1])
    record(abs(offset) < 1, "clock in step with the firewall NTP (immutability expiry)", f"offset {offset:+.3f} s")
    # Issue #29: the time-shift lock turns new backups mutable while the jobs only warn.
    lk = repo_lock.state()
    record(not lk.get("lock"), "no time-shift lock (immutability changes allowed)",
           f"retainLock {'PRESENT' if lk.get('lock') else 'absent'}")
    record(lk["used"] < 0.9, f"time-shift budget below 90% (lock at {repo_lock.LIMIT} s of clock jumps)",
           f"moveTime {lk['move']} s = {100 * lk['used']:.0f}%")
    record(lk.get("files", 0) > 0 and lk.get("mutable") == 0, "every backup file immutable (chattr +i)",
           f"{lk.get('mutable')} mutable of {lk.get('files')}")
    # The hypervisor's guest agent: no root command or file access, but still a clean shutdown.
    ex = str(pve.api("POST", f"qemu/{repo_lock.REPO_VMID}/agent/exec", [("command", "id")]))
    ping = pve.api("POST", f"qemu/{repo_lock.REPO_VMID}/agent/ping").get("data") is not None
    record("has been disabled" in ex and ping, "hypervisor guest agent: exec refused, ping (shutdown path) kept",
           ("exec disabled" if "has been disabled" in ex else ex[:60]) + f", ping {'ok' if ping else 'FAILED'}")

    v = dict(line.split("=", 1) for line in veeam.ps(VEEAM_VIEW).splitlines() if "=" in line)
    record(v.get("hardened") == "True", "Veeam: repository is a hardened repository", f"IsLinuxHardened {v.get('hardened')}")
    record(v.get("immutable") == "True" and v.get("days") == str(IMMUTABLE_DAYS),
           f"Veeam: immutability on, {IMMUTABLE_DAYS} days", f"enabled {v.get('immutable')}, {v.get('days')} days")
    record(set(v.get("creds", "x").replace("-", "")) == {"0"} and v.get("stored") == "0",
           "Veeam: no credentials stored for the repository (single-use)",
           f"CredsId {v.get('creds')}, saved credentials for {USER}: {v.get('stored')}")

    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    passed = len(rows) - failures
    with open(report_file, "w") as fh:
        fh.write("# Hardened repository test report\n\n")
        fh.write(f"Generated by `scripts/backup-hardening-test.sh`: probes {REPO['name']} from the Veeam server "
                 f"({VEEAM['name']}, as an attacker who owns it), from another server ({OTHER['name']}) and from the "
                 "admin host, then reads the repository's state and Veeam's view of it. Read-only.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{passed}/{len(rows)} passed** in {time.time() - t0:.0f} s\n\n")
        fh.write("| | Check | Observed |\n| --- | --- | --- |\n")
        for ok, check, observed in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {check} | {' '.join(observed.replace('|', '/').split())} |\n")
    print(f"--- {passed}/{len(rows)} passed - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
