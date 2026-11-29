#!/usr/bin/env python3
"""Cluster failover test: live migration under continuous ping, then a hard node failure.

1. Live migration: each guest moves to the other node and back while hq-san01 pings it every
   0.2 s with timestamps. Measured: migration time, lost packets, longest gap between replies.
   The guest must not reboot (same boot_id).
2. Node failure: hq-hv01 is powered off hard (Proxmox stop, like pulling the power). Measured:
   time until the cluster marks it Down, until its guest is Online on hq-hv02, and until the guest
   answers again (RTO). The guest on hq-hv02 must keep running without a gap and the CSV must stay
   online. Then hq-hv01 is started, rejoins, and its guest is live-migrated back (failback).

Cluster cmdlets run on a node without -Cluster: they talk to the local cluster service. With
-Cluster over WinRM they return nothing on a node that does not hold the cluster name.

Usage: run.py <report.md>       (scripts/cluster-failover-test.sh)
"""
import datetime
import os
import re
import subprocess
import sys
import threading
import time

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import pve  # noqa: E402
from remote import Win, ssh_key, wait_port  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
NODES = {"hq-hv01": ("172.16.20.31", 301), "hq-hv02": ("172.16.20.32", 302)}
PROBE = "172.16.20.41"  # hq-san01: same VLAN as the guests, pings them
MAX_LM_LOST = 5  # packets at 0.2 s = 1 s of outage
INTERVAL = 0.2


def guests() -> list[dict]:
    with open(os.path.join(ROOT, "ansible", "inventory", "group_vars", "all.yml")) as fh:
        return yaml.safe_load(fh)["cluster_guests"]


class Pinger:
    """ping -D from hq-san01 in a thread; replies with their epoch timestamps."""

    def __init__(self, ip: str, seconds: int):
        self.ip, self.seconds, self.out = ip, seconds, ""
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        # Not "ping -w": with a deadline, iputils ping exits at the first ICMP error - the "Destination
        # Host Unreachable" that comes once the dead node's guest drops out of ARP. The first runs'
        # pings stopped there, 60 s in, and the RTO check passed on the replies from before the
        # failure. timeout -s INT runs it for the whole window and still prints the statistics.
        _, self.out = ssh_key(PROBE, f"timeout -s INT {self.seconds} ping -D -n -i {INTERVAL} -W 1 {self.ip}",
                              timeout=self.seconds + 60)
        if os.environ.get("PING_LOG_DIR"):  # raw output for diagnosis
            with open(os.path.join(os.environ["PING_LOG_DIR"], f"ping-{self.ip}-{int(time.time())}.log"), "w") as fh:
                fh.write(self.out)

    def start(self) -> "Pinger":
        self.thread.start()
        time.sleep(1)
        return self

    def result(self) -> dict:
        self.thread.join(timeout=self.seconds + 90)
        replies = [float(t) for t in re.findall(r"^\[(\d+\.\d+)\] \d+ bytes from", self.out, re.M)]
        m = re.search(r"(\d+) packets transmitted, (\d+) received.*time (\d+)ms", self.out)
        sent, got, ran = (int(m.group(1)), int(m.group(2)), int(m.group(3)) / 1000) if m else (0, 0, 0)
        if ran < self.seconds - 5:
            raise RuntimeError(f"ping to {self.ip} ran {ran:.0f} s of {self.seconds} s - its result would be partial")
        gaps = [b - a for a, b in zip(replies, replies[1:])]
        return {"sent": sent, "received": got, "lost": sent - got, "replies": replies,
                "max_gap": max(gaps) if gaps else None}


def guest_boot_id(ip: str) -> str:
    rc, out = ssh_key(ip, "cat /proc/sys/kernel/random/boot_id", timeout=30)
    return out.strip() if rc == 0 else ""


def main(report_file: str) -> int:
    gs = guests()
    rows, events, failures = [], [], 0
    t0 = time.time()

    def event(text: str) -> None:
        events.append((f"{time.time() - t0:5.0f} s", text))
        print(f"--- [{time.time() - t0:4.0f}s] {text}", flush=True)

    def record(ok: bool, phase: str, check: str, observed: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, phase, check, observed))
        print(f"    [{'PASS' if ok else 'FAIL'}] {phase}: {check} - {observed}", flush=True)

    def win(node: str, timeout: int = 300) -> Win:
        return Win(node, NODES[node][0], timeout=timeout)

    def member() -> str:
        """A node whose cluster service runs (cluster cmdlets need one)."""
        for n in NODES:
            try:
                if win(n).ps("(Get-Service ClusSvc).Status") == "Running":
                    return n
            except Exception:  # noqa: BLE001 - a powered-off node
                pass
        raise RuntimeError("no node with a running cluster service")

    def migrate(on: str, name: str, dst: str) -> float:
        # -ErrorAction Stop: a failed move must fail the call, not return quickly with the VM unmoved
        return float(win(on).ps(f"(Measure-Command {{ Move-ClusterVirtualMachineRole -Name {name} -Node {dst} "
                                "-MigrationType Live -ErrorAction Stop | Out-Null }).TotalSeconds"))

    def boot_id_when_up(ip: str, wait: int = 180) -> str:
        start = time.time()
        while time.time() - start < wait:
            b = guest_boot_id(ip)
            if b:
                return b
            time.sleep(5)
        return ""

    def groups(node: str) -> dict:
        out = win(node).ps("Get-ClusterGroup | ForEach-Object { \"$($_.Name)|$($_.OwnerNode)|$($_.State)\" }")
        return {n: (o, s) for n, o, s in (line.split("|") for line in out.splitlines())}

    print("--- live migration under continuous ping", flush=True)
    for g in gs:
        other = next(n for n in NODES if n != g["preferred"])
        for src, dst in ((g["preferred"], other), (other, g["preferred"])):
            boot = guest_boot_id(g["ip"])
            ping = Pinger(g["ip"], 40).start()
            time.sleep(5)
            secs = migrate(member(), g["name"], dst)
            r = ping.result()
            owner = groups(dst)[g["name"]]
            same = guest_boot_id(g["ip"]) == boot != ""
            record(owner == (dst, "Online"), "live migration", f"{g['name']} {src} -> {dst}", f"done in {secs:.1f} s")
            record(r["lost"] <= MAX_LM_LOST and r["received"] > 0, "live migration",
                   f"{g['name']}: ping every {INTERVAL} s, at most {MAX_LM_LOST} lost (1 s)",
                   f"{r['lost']} of {r['sent']} lost, longest gap {r['max_gap']:.2f} s" if r["max_gap"] else f"{r}")
            record(same, "live migration", f"{g['name']} kept running (same boot_id)", "same boot_id" if same else "rebooted")

    print("--- hard failure of hq-hv01", flush=True)
    victim = next(g for g in gs if g["preferred"] == "hq-hv01")
    survivor = next(g for g in gs if g["preferred"] == "hq-hv02")
    boot = guest_boot_id(victim["ip"])
    ping_victim = Pinger(victim["ip"], 420).start()
    ping_survivor = Pinger(survivor["ip"], 420).start()
    time.sleep(5)
    event("POWER OFF hq-hv01 (Proxmox stop)")
    off = time.time()
    try:
        pve.wait_task(pve.api("POST", f"qemu/{NODES['hq-hv01'][1]}/status/stop", [])["data"])
        down = online = None
        while time.time() - off < 400 and online is None:
            try:
                st = win("hq-hv02").ps("\"$((Get-ClusterNode hq-hv01).State)|$((Get-ClusterGroup " + victim["name"] +
                                       ").OwnerNode)|$((Get-ClusterGroup " + victim["name"] + ").State)\"")
            except Exception:  # noqa: BLE001 - the cluster API is briefly unavailable during the regroup
                st = "?|?|?"
            node_state, owner, state = st.split("|")
            if down is None and node_state == "Down":
                down = time.time() - off
                event(f"cluster: hq-hv01 Down after {down:.0f} s")
            if owner == "hq-hv02" and state == "Online":
                online = time.time() - off
                event(f"cluster: {victim['name']} Online on hq-hv02 after {online:.0f} s")
            time.sleep(2)
        # The guest's boot after the restart, then the end of the ping windows.
        new_boot = boot_id_when_up(victim["ip"])
        r = ping_victim.result()
        # The outage as a client sees it: the longest silence between two replies, on hq-san01's own
        # clock (never mixed with this host's clock), and the replies that came after it.
        gaps = [(b - a, i) for i, (a, b) in enumerate(zip(r["replies"], r["replies"][1:]))]
        outage, at = max(gaps) if gaps else (None, None)
        after = len(r["replies"]) - at - 1 if at is not None else 0
        rs = ping_survivor.result()
        csv = win("hq-hv02").ps("\"$((Get-ClusterSharedVolume CSV).State) owner $((Get-ClusterSharedVolume CSV).OwnerNode)\"")
        record(down is not None, "node failure", "cluster detects hq-hv01 Down", f"after {down:.0f} s" if down else "not within 400 s")
        record(online is not None, "node failure", f"{victim['name']} restarted on hq-hv02 by the cluster",
               f"Online after {online:.0f} s" if online else "not within 400 s")
        record(outage is not None and after > 0, "node failure", f"RTO: {victim['name']} answers again",
               f"outage {outage:.0f} s (longest silence between replies), {after} replies after it"
               if outage is not None and after > 0 else f"sent {r['sent']}, received {r['received']}, no reply after the outage")
        record(new_boot not in ("", boot), "node failure",
               f"{victim['name']} was restarted (new boot_id), as expected for an unplanned failover", "new boot_id")
        record(rs["lost"] <= MAX_LM_LOST, "node failure", f"{survivor['name']} on hq-hv02 kept running meanwhile",
               f"{rs['lost']} of {rs['sent']} lost, longest gap {rs['max_gap']:.2f} s" if rs["max_gap"] else f"{rs}")
        record(csv.startswith("Online"), "node failure", "CSV stays online", csv)
    finally:
        event("POWER ON hq-hv01")
        pve.start(NODES["hq-hv01"][1])
    wait_port(NODES["hq-hv01"][0], 5986)
    up, start = None, time.time()
    while time.time() - start < 300:
        try:
            if win("hq-hv02").ps("(Get-ClusterNode hq-hv01).State") == "Up":
                up = time.time() - start
                break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(5)
    if up is None:
        # Node quarantine (2016+): a node removed from membership 3 times within an hour is kept out
        # for 2 h - repeated drills trigger it. A deliberate drill is not a flapping node: clear it.
        status = win("hq-hv02").ps("(Get-ClusterNode hq-hv01).StatusInformation")
        if status == "Quarantined":
            event("hq-hv01 is Quarantined (3+ removals within an hour): Start-ClusterNode -ClearQuarantine on it")
            # On the node itself: from the other node it must start ClusSvc remotely - a double hop.
            win("hq-hv01").ps("Start-ClusterNode -ClearQuarantine -ErrorAction Stop | Out-Null")
            start = time.time()
            while time.time() - start < 300 and up is None:
                if win("hq-hv02").ps("(Get-ClusterNode hq-hv01).State") == "Up":
                    up = time.time() - start
                time.sleep(5)
    record(up is not None, "recovery", "hq-hv01 rejoins the cluster", f"Up {up:.0f} s after WinRM answered" if up else "not Up in 10 min")
    if up is not None:
        # Right after the node is Up its Hyper-V service may not accept migrations yet: retry.
        secs, start = None, time.time()
        while secs is None and time.time() - start < 180:
            try:
                secs = migrate("hq-hv02", victim["name"], "hq-hv01")
            except Exception:  # noqa: BLE001
                time.sleep(10)
        secs = secs if secs is not None else float("nan")
        final = groups("hq-hv01")
        ok = all(final.get(g["name"]) == (g["preferred"], "Online") for g in gs)
        record(ok, "recovery", f"failback: {victim['name']} live-migrated to hq-hv01, every guest on its preferred node",
               f"{secs:.1f} s; " + ", ".join(f"{n}@{o} {s}" for n, (o, s) in sorted(final.items()) if n.startswith("hq-app")))

    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    passed = len(rows) - failures
    with open(report_file, "w") as fh:
        fh.write("# Cluster failover test report\n\n")
        fh.write("Generated by `scripts/cluster-failover-test.sh` on cluster hq-hvc01: every guest live-migrated to the "
                 f"other node and back while hq-san01 pinged it every {INTERVAL} s, then hq-hv01 powered off hard "
                 "(Proxmox stop) with a guest on it, then started again and the guest migrated back.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{passed}/{len(rows)} passed** in {(time.time() - t0) / 60:.0f} min\n\n")
        fh.write("## Node failure timeline\n\n| Time | Event |\n| --- | --- |\n")
        for t, text in events:
            fh.write(f"| {t.strip()} | {text} |\n")
        fh.write("\n## Checks\n\n| | Phase | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, phase, check, observed in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {phase} | {check} | {' '.join(observed.replace('|', '/').split())} |\n")
    print(f"--- {passed}/{len(rows)} passed - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
