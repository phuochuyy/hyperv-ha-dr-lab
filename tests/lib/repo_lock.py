#!/usr/bin/env python3
"""The hardened repository's time-shift lock (issue #29, docs/runbooks/hardened-repo-time-lock.md).

Veeam's immutability service sums every forward clock jump it sees into `moveTime`
(/etc/veeam/immureposvc/timeLog). Above 86400 s it creates `retainLock` and refuses every
immutability change (Veeam KB4482): new backups are written but stay MUTABLE, and jobs fail with
"repository time shift detected". To the service, a VM powered off for hours looks exactly like
an attacker moving the clock forward to expire the immutability - so a RAM profile that keeps
hq-bkr01 off spends the same 24 h budget.

Each hardened repository keeps its own budget: hq-bkr01 (primary) and br-bkr01 (the off-site
copy at Branch, #25). A repository whose VM is not running is skipped by `check`.

    repo_lock.py check [REPO]                         state, budget used, the VM's recent power-off windows
    repo_lock.py reset REPO --i-verified-the-cause    remove the lock (refused unless the clock is in step)

`reset` never runs by itself: a profile switch only reports. Library use: state(), off_windows(), running().
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pve  # noqa: E402
from remote import ssh_key  # noqa: E402

# Each repository's clock follows its own site's firewall, which follows the host's chrony.
REPOS = {
    "hq-bkr01": {"ip": "172.16.20.52", "vmid": 322, "ntp": "172.16.20.1"},  # hq-fw01
    "br-bkr01": {"ip": "172.17.20.52", "vmid": 323, "ntp": "172.17.20.1"},  # br-fw01
}
PRIMARY = "hq-bkr01"
LIMIT = 86400  # maxDeltaValueInSec, kept at the default (ADR-0006)
WARN = 0.5  # share of the budget at which profile switches warn
DIR = "/etc/veeam/immureposvc"
REPO_PATH = "/mnt/veeamrepo"


def sntp(ntp: str) -> str:
    """Clock offset to the NTP source over SNTP (no NTP client tool needed on the repository)."""
    return ("python3 -c 'import socket,struct,time; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.settimeout(3); "
            f"t0=time.time(); s.sendto(b\"\\x1b\"+47*b\"\\0\",(\"{ntp}\",123)); d=s.recv(48); t1=time.time(); "
            "a,b=struct.unpack(\"!II\",d[40:48]); print(round(a-2208988800+b/2**32-(t0+t1)/2,3))'")


STATE = (f"sudo test -e {DIR}/retainLock && echo lock=1 || echo lock=0; "
         f"sudo sed -n 's/.*moveTime=\"\\([0-9]*\\)\".*/move=\\1/p' {DIR}/timeLog; echo; "  # timeLog has no final newline
         # Backup files (full, increment, reverse increment): each must carry the immutable flag.
         f"sudo find {REPO_PATH} -type f \\( -name '*.vbk' -o -name '*.vib' -o -name '*.vrb' \\) -exec lsattr {{}} + "
         "| awk '{n++; if ($1 !~ /i/) m++} END {print \"files=\" n+0; print \"mutable=\" m+0}'")


def running(repo: str) -> bool:
    return pve.status(REPOS[repo]["vmid"]) == "running"


def state(repo: str = PRIMARY) -> dict:
    """lock, moveTime, budget used, backup files and how many are mutable, clock offset."""
    r = REPOS[repo]
    rc, out = ssh_key(r["ip"], STATE, timeout=120)
    if rc:
        raise RuntimeError(f"{repo}: {out[-200:]}")
    s = {k: int(v) for k, v in (line.split("=", 1) for line in out.splitlines() if "=" in line)}
    s.setdefault("move", 0)
    s["used"] = s["move"] / LIMIT
    rc, out = ssh_key(r["ip"], sntp(r["ntp"]), timeout=30)
    s["offset"] = float(out.splitlines()[-1]) if rc == 0 else None
    return s


def off_windows(repo: str = PRIMARY, days: int = 7) -> list[tuple[datetime.datetime, datetime.datetime]]:
    """When the repository VM was powered off, from the Proxmox task log (stop/shutdown -> start)."""
    since = (datetime.datetime.now() - datetime.timedelta(days=days)).timestamp()
    tasks = pve.api("GET", f"tasks?vmid={REPOS[repo]['vmid']}&limit=500&since={int(since)}").get("data") or []
    events = sorted((t["starttime"], t["type"]) for t in tasks
                    if t.get("type") in ("qmstart", "qmshutdown", "qmstop") and t.get("status") == "OK")
    out, off_at = [], None
    for ts, kind in events:
        if kind in ("qmshutdown", "qmstop"):
            off_at = off_at or ts
        elif off_at:
            out.append((datetime.datetime.fromtimestamp(off_at), datetime.datetime.fromtimestamp(ts)))
            off_at = None
    return out


def describe(s: dict) -> str:
    offset = f"clock offset {s['offset']:+.3f} s" if s.get("offset") is not None else "clock offset unknown"
    return (f"retainLock {'PRESENT' if s.get('lock') else 'absent'}, moveTime {s['move']} s "
            f"= {100 * s['used']:.0f}% of {LIMIT} s, {s.get('mutable', '?')}/{s.get('files', '?')} backup files mutable, "
            f"{offset}")


def report(repo: str) -> dict:
    s = state(repo)
    print(f"{repo}: {describe(s)}")
    wins = off_windows(repo)
    total = sum((b - a).total_seconds() for a, b in wins)
    for a, b in wins:
        print(f"  powered off {a:%Y-%m-%d %H:%M} -> {b:%Y-%m-%d %H:%M} ({(b - a).total_seconds() / 3600:.1f} h)")
    print(f"  power-off time in the last 7 days: {total:.0f} s (compare with moveTime: a much larger moveTime "
          "than the power-off windows explain is a real clock jump - treat as an attack, see the runbook)")
    return s


def main(argv: list) -> int:
    names = [a for a in argv[1:] if not a.startswith("--")]
    if not argv or argv[0] not in ("check", "reset") or any(n not in REPOS for n in names) or len(names) > 1 \
            or (argv[0] == "reset" and not names):
        sys.exit(__doc__)
    if argv[0] == "check":
        locked = False
        for repo in names or list(REPOS):
            if not running(repo):
                print(f"{repo}: VM {REPOS[repo]['vmid']} not running - skipped")
                continue
            locked |= bool(report(repo).get("lock"))
        return 1 if locked else 0
    repo = names[0]
    r, s = REPOS[repo], report(repo)
    if not s.get("lock"):
        print("no lock: nothing to reset")
        return 0
    if "--i-verified-the-cause" not in argv:
        print("refused: read docs/runbooks/hardened-repo-time-lock.md, verify the cause, then add --i-verified-the-cause")
        return 2
    if s["offset"] is None or abs(s["offset"]) >= 1:
        print(f"refused: the repository clock is not within 1 s of {r['ntp']} ({s['offset']}) - fix the clock first")
        return 2
    rc, out = ssh_key(r["ip"], f"sudo chattr -i {DIR}/retainLock && sudo rm -f {DIR}/retainLock && "
                               "sudo systemctl restart veeamtransport && echo reset-ok", timeout=120)
    print(out[-300:])
    after = state(repo)
    print(f"after: {repo}: " + describe(after))
    return 0 if rc == 0 and not after.get("lock") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
