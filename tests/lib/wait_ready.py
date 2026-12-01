#!/usr/bin/env python3
"""Wait until the services a RAM profile's tests need answer, not just the VMs being on.

- cluster: both cluster nodes Up, every clustered guest Online and answering SSH;
- backup: the cluster, plus hq-fs01, and the Veeam server accepting Connect-VBRServer (its
  services take minutes after boot);
- dr: both DCs replicating without failures, the restore worker's SSH, hq-fs01 and the Veeam
  server.

Usage: wait_ready.py cluster|backup|dr       (scripts/test-all.sh)
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from drill import BKP, veeam  # noqa: E402
from remote import Win, ssh_key  # noqa: E402

TIMEOUT_S = 20 * 60
NODE = ("hq-hv01", "172.16.20.31")
GUESTS = ["172.16.20.71", "172.16.20.72"]
FS = ("hq-fs01", "172.16.20.21")


def cluster() -> str:
    out = Win(*NODE).ps("$n = @(Get-ClusterNode | Where-Object State -ne 'Up').Count; "
                        "$g = @(Get-ClusterGroup | Where-Object { $_.GroupType -eq 'VirtualMachine' -and $_.State -ne 'Online' }).Count; "
                        "\"$n $g\"")
    if out != "0 0":
        return f"cluster not ready (nodes not Up, guests not Online: {out})"
    for ip in GUESTS:
        if ssh_key(ip, "true", timeout=20)[0]:
            return f"guest {ip} not answering SSH"
    return ""


def file_server() -> str:
    Win(*FS).ps("'ok'")
    return ""


def veeam_ready() -> str:
    veeam(Win(BKP["name"], BKP["ip"], timeout=120), "\"ok=1\"")
    return ""


def domain() -> str:
    for name, ip in (("hq-dc01", "172.16.20.11"), ("br-dc01", "172.17.20.11")):
        out = Win(name, ip).ps("@(repadmin /showrepl localhost /csv | ConvertFrom-Csv | "
                               "Where-Object { [int]$_.'Number of Failures' -gt 0 }).Count")
        if out != "0":
            return f"{name}: {out} failing replication links"
    if ssh_key("172.16.20.41", "true", timeout=20)[0]:
        return "hq-san01 not answering SSH"
    return ""


CHECKS = {
    "cluster": [cluster],
    "backup": [cluster, file_server, veeam_ready],
    "dr": [domain, file_server, veeam_ready],
    # Every lab VM (capacity runs): both DCs replicating, the cluster and its guests, the file
    # server and Veeam all answering at once.
    "full": [domain, cluster, file_server, veeam_ready],
}


def main(profile: str) -> int:
    start = time.time()
    for check in CHECKS[profile]:
        why = "starting"
        while time.time() - start < TIMEOUT_S:
            try:
                why = check()
            except Exception as exc:  # not up yet: WinRM refused, a service still starting
                why = (str(exc).splitlines() or [type(exc).__name__])[0][:120]
            if not why:
                break
            time.sleep(15)
        else:
            print(f"--- {profile}: not ready after {TIMEOUT_S // 60} min: {why}")
            return 1
    print(f"--- {profile}: ready after {time.time() - start:.0f} s")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in CHECKS:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
