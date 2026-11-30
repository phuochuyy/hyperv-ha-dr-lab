#!/usr/bin/env python3
r"""DR drill - failed domain controller: hq-dc01 loses power and its disk; restore it non-authoritatively.

hq-dc01 holds every FSMO role, DNS and DHCP (in failover with br-dc01). The drill destroys it
the way hardware fails, rebuilds it from its Veeam Agent backup on a new disk, and proves the
restored DC rejoined the domain without rolling anything back.

Before the failure:
1. Health gate: replication has no failures in either direction, and DHCP failover is Normal.
2. The nightly backup runs: restore point P of the agent job "AGENT hq-dc01" (entire computer,
   application-aware).
3. AD keeps changing after the backup. Two users are created, both missing from P:
   - one on br-dc01;
   - one on hq-dc01 itself.
   Each is replicated to the other DC.

The failure:
4. Power is cut (hard stop) and the system disk is lost: it is detached from the VM. The drill
   keeps it as unused0 for rollback and deletes it only if every check passes.

The restore, like a replacement server:
5. The Proxmox API hot-plugs a new, empty 40 GB disk into the restore worker hq-san01.
6. Veeam publishes P's disk read-only over vPower NFS, to the worker only
   (`Publish-VBRBackupDisk`).
7. The worker writes the image onto the new disk and moves the GPT backup header to the disk's
   end.
8. The API moves the disk to hq-dc01 as its system disk.
9. First boot. Veeam's image of a DC boots into **Directory Services Restore Mode** (bcdedit
   safeboot DsRepair), where AD DS does not run. From the console (the guest agent, as SYSTEM)
   the restore is marked, as in Microsoft's non-authoritative restore procedure:
   - `NTDS\Parameters\Database restored from backup` = 1;
   - safeboot is removed, and the server reboots.
   Until then the copy cannot replicate, so a failure up to here puts the original disk back.
10. Normal boot. AD DS sees the flag, then:
   - resets its invocationID (other DCs then replicate everything written since P back to it);
   - discards its RID pool.
   Without the flag this would be a USN rollback. A new VM-GenerationID would also signal the
   restore, but Proxmox lets only root@pam change `vmgenid` (ADR-0005).

Verify:
- the invocationID change is logged (event 1109), and the RID pool was invalidated (event 16654);
- the invocationID changed, and a new user created on hq-dc01 gets a SID nobody else has;
- both post-backup users are on hq-dc01 again, including the one it wrote itself;
- replication has no failures both ways;
- no USN rollback (event 2095, "Dsa Not Writable");
- SYSVOL and NETLOGON are shared;
- dcdiag passes;
- DHCP failover is Normal;
- a member server's secure channel works against hq-dc01;
- the next backup of hq-dc01 succeeds.

RTO: from the power cut to hq-dc01 healthy (replicating, SYSVOL shared, dcdiag clean). RPO
(image) is P's age at the power cut. For AD data, the measure that matters is how many
post-backup objects were lost.

Usage: dc_restore.py <report.md>       (scripts/dr-drill.sh dc)
"""
import os
import re
import secrets as rnd
import shlex
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from drill import BKP, Drill, age_s, agent_backup, veeam  # noqa: E402
from pve import agent_exec, api, wait_agent, wait_task  # noqa: E402
from remote import Win, ssh_key, wait_port  # noqa: E402

DC = {"name": "hq-dc01", "ip": "172.16.20.11", "vmid": 201}
PARTNER = {"name": "br-dc01", "ip": "172.17.20.11"}
WORKER = {"name": "hq-san01", "ip": "172.16.20.41", "vmid": 311}
MEMBER = {"name": "hq-fs01", "ip": "172.16.20.21"}
JOB = "AGENT hq-dc01"
DOMAIN = "corp.huylab.internal"
NCS = ["DC=corp,DC=huylab,DC=internal", "CN=Configuration,DC=corp,DC=huylab,DC=internal",
       "CN=Schema,CN=Configuration,DC=corp,DC=huylab,DC=internal",
       "DC=DomainDnsZones,DC=corp,DC=huylab,DC=internal", "DC=ForestDnsZones,DC=corp,DC=huylab,DC=internal"]
SLOT, SERIAL, SIZE_GB = "scsi9", "dr-restore", 40
DEV = f"/dev/disk/by-id/scsi-SQEMU_QEMU_HARDDISK_{SERIAL}"  # udev names it after the serial (VPD page 0x80)
MOUNT = "/mnt/veeam-publish"  # role restore_worker
RTO_TARGET_S = 60 * 60

# Replication state as seen by one DC (run on that DC: repadmin cannot bind to another DC over WinRM).
SHOWREPL = r"""
$rows = repadmin /showrepl localhost /csv | ConvertFrom-Csv
"rows=$(@($rows).Count)"
"failures=$((@($rows) | Measure-Object -Property 'Number of Failures' -Sum).Sum)"
"""
# Pull every naming context from the partner now instead of waiting for the schedule.
REPLICATE = "\n".join(f"repadmin /replicate localhost %SRC% '{nc}' | Out-Null" for nc in NCS)
HEALTH = r"""
$dc = Get-ADDomainController -Identity '%NAME%' -Server localhost
"invocation=$($dc.InvocationId)"
"users=$(@('%U1%', '%U2%' | Where-Object { Get-ADUser -Filter "SamAccountName -eq '$_'" -Server localhost }).Count)"
"sysvol=$(@(Get-SmbShare -Name SYSVOL, NETLOGON -ErrorAction SilentlyContinue).Count)"
"ready=$((Get-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Services\Netlogon\Parameters).SysvolReady)"
"""
# Run in the restored DC through the guest agent (as SYSTEM): the console of a server in DSRM.
DSRM_STATE = r"""
"boot=$((Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o'))"
$l = bcdedit /enum '{current}' | Select-String '^safeboot\s+(\S+)'
"safeboot=$(if ($l) { $l.Matches[0].Groups[1].Value })"
"ntds=$((Get-Service NTDS).Status)"
"""
# Microsoft's non-authoritative restore: the restore marks the database, then the DC restarts
# normally. On that start AD DS resets its invocationID and discards its RID pool.
DSRM_MARK = r"""
reg add 'HKLM\SYSTEM\CurrentControlSet\Services\NTDS\Parameters' /v 'Database restored from backup' /t REG_DWORD /d 1 /f | Out-Null
bcdedit /deletevalue '{current}' safeboot | Out-Null
"flag=$((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\NTDS\Parameters').'Database restored from backup')"
$l = bcdedit /enum '{current}' | Select-String '^safeboot\s+(\S+)'
"safeboot=$(if ($l) { $l.Matches[0].Groups[1].Value })"
shutdown /r /t 5 /d p:4:1 /c 'DR drill: restore marked, leaving DSRM' | Out-Null
"""
# A new user on the restored DC: its RID, the post-backup user's RID, and how many objects hold the new SID.
RID_CHECK = r"""
New-ADUser -Name '%NEW%' -SamAccountName '%NEW%' -Enabled $false -Description 'DR drill' -Server localhost
$n = (Get-ADUser '%NEW%' -Server localhost).SID
$o = (Get-ADUser '%OLD%' -Server localhost).SID
"new=$($n.Value.Split('-')[-1])"
"old=$($o.Value.Split('-')[-1])"
"dupes=$(@(Get-ADObject -Filter "objectSid -eq '$($n.Value)'" -Server localhost).Count)"
"""
DCDIAG = ("dcdiag /s:localhost /test:Advertising /test:Replications /test:FsmoCheck /test:KnowsOfRoleHolders "
          "/test:RidManager /test:NetLogons /test:SysVolCheck /test:Services /q")


def kv(text: str) -> dict:
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def config(vmid: int) -> dict:
    return api("GET", f"qemu/{vmid}/config").get("data") or {}


def set_config(vmid: int, **opts: str) -> None:
    """POST (async) so that hot-plug changes are applied, then wait for the task."""
    r = api("POST", f"qemu/{vmid}/config", list(opts.items()))
    if not r.get("data"):
        raise RuntimeError(f"config {vmid} {opts}: {r.get('message')}")
    wait_task(r["data"], 300)


def guest_ps(script: str) -> str:
    rc, out = agent_exec(DC["vmid"], ["powershell.exe", "-NoProfile", "-Command", script], timeout=120)
    if rc:
        raise RuntimeError(f"guest agent: {out[-200:]}")
    return out


def worker(cmd: str, timeout: int = 300) -> tuple[int, str]:
    return ssh_key(WORKER["ip"], f"sudo bash -c {shlex.quote(cmd)}", timeout=timeout)


def rollback(old_disk: str, boot: str) -> None:
    """Put hq-dc01's original disk back and start it; remove the worker's drill disk."""
    print("!!! drill aborted before the restored disk booted: rolling back to the original disk", flush=True)
    for x in veeam(Win(BKP["name"], BKP["ip"]), "\"ids=$((Get-VBRPublishedBackupDiskSession).Id -join ',')\"").get("ids", "").split(","):
        if x:
            veeam(Win(BKP["name"], BKP["ip"]), f"Unpublish-VBRBackupDisk -Session (Get-VBRPublishedBackupDiskSession -Id '{x}') | Out-Null")
    worker(f"umount {MOUNT} 2>/dev/null; d=$(readlink -f {DEV}) && echo 1 > /sys/block/${{d##*/}}/device/delete; true")
    drill_vol = config(WORKER["vmid"]).get(SLOT, "").split(",")[0]
    if drill_vol:
        set_config(WORKER["vmid"], delete=SLOT)  # detached: the volume becomes unusedN
        key = next((k for k, v in config(WORKER["vmid"]).items() if k.startswith("unused") and v == drill_vol), "")
        if key:
            set_config(WORKER["vmid"], delete=key)  # deleting an unused entry destroys the volume
    vol = old_disk.split(",")[0]
    if (api("GET", f"qemu/{DC['vmid']}/status/current").get("data") or {}).get("status") == "running":
        wait_task(api("POST", f"qemu/{DC['vmid']}/status/stop", [])["data"])  # the restored copy never ran AD DS
    cfg = config(DC["vmid"])
    if cfg.get("scsi0", "").split(",")[0] != vol:
        if "scsi0" in cfg:
            set_config(DC["vmid"], delete="scsi0")
        set_config(DC["vmid"], scsi0=old_disk, boot=boot)
    # The health gate made sure hq-dc01 had no unused disk before the drill: any now is the drill's.
    for key, v in config(DC["vmid"]).items():
        if key.startswith("unused") and v != vol:
            set_config(DC["vmid"], delete=key)
    if (api("GET", f"qemu/{DC['vmid']}/status/current").get("data") or {}).get("status") != "running":
        wait_task(api("POST", f"qemu/{DC['vmid']}/status/start", [])["data"])
    print(f"!!! hq-dc01 is back on {vol}; check unused disks on VMs {DC['vmid']} and {WORKER['vmid']}", flush=True)


def main(report_file: str) -> int:
    d = Drill("dc", "Failed domain controller (non-authoritative restore)",
              "hq-dc01 (every FSMO role, DNS, DHCP) loses power and its system disk. It is rebuilt from its Veeam Agent "
              "backup onto a new disk through the restore worker, boots into DSRM where the restore is marked, and rejoins the domain "
              "non-authoritatively: br-dc01 replicates back everything written since the backup.")
    bkp = Win(BKP["name"], BKP["ip"], timeout=3600)
    partner, member = Win(PARTNER["name"], PARTNER["ip"]), Win(MEMBER["name"], MEMBER["ip"])
    dc = Win(DC["name"], DC["ip"])

    # 1. Health gate.
    cfg = config(DC["vmid"])
    a, b = kv(dc.ps(SHOWREPL)), kv(partner.ps(SHOWREPL))
    dhcp = dc.ps("(Get-DhcpServerv4Failover).State")
    clean = not any(k.startswith("unused") for k in cfg) and SLOT not in config(WORKER["vmid"])
    if not d.check(a.get("failures") == "0" and b.get("failures") == "0" and dhcp == "Normal" and clean,
                   "health gate: replication and DHCP failover healthy, no leftover drill disks",
                   f"hq-dc01 {a.get('failures')} / br-dc01 {b.get('failures')} replication failures over {a.get('rows')}+{b.get('rows')} links; "
                   f"DHCP failover {dhcp}; leftovers {'none' if clean else 'PRESENT'}"):
        return d.write(report_file)
    old_inv = kv(dc.ps(HEALTH.replace("%NAME%", DC["name"]).replace("%U1%", "-").replace("%U2%", "-")))["invocation"]
    old_disk, boot = cfg["scsi0"], cfg.get("boot", "order=scsi0")

    # 2. Backup.
    d.event(f"nightly backup: {JOB}")
    r = agent_backup(bkp, JOB)
    point = (r.get("point_id", ""), r.get("point", ""))
    d.check(r.get("result") == "Success", f"backup job '{JOB}' (application-aware)", f"{r.get('result')} in {r.get('seconds')} s, restore point {point[1]}")

    # 3. Post-backup AD changes, one per DC, each replicated to the other DC.
    tok = rnd.token_hex(3)
    u_partner, u_local, u_rid = f"drill-br-{tok}", f"drill-hq-{tok}", f"drill-rid-{tok}"
    partner.ps(f"New-ADUser -Name '{u_partner}' -SamAccountName '{u_partner}' -Enabled $false -Description 'DR drill' -Server localhost; "
               + REPLICATE.replace("%SRC%", DC["name"]))
    dc.ps(f"New-ADUser -Name '{u_local}' -SamAccountName '{u_local}' -Enabled $false -Description 'DR drill' -Server localhost; "
          + REPLICATE.replace("%SRC%", PARTNER["name"]))
    partner.ps(REPLICATE.replace("%SRC%", DC["name"]))
    on_both = [kv(w.ps(HEALTH.replace("%NAME%", DC["name"]).replace("%U1%", u_partner).replace("%U2%", u_local)))["users"] for w in (dc, partner)]
    d.event(f"AD changes after the backup: {u_partner} on br-dc01, {u_local} on hq-dc01")
    d.check(on_both == ["2", "2"], "post-backup users exist on both DCs (and are not in the restore point)",
            f"{u_partner}, {u_local}: hq-dc01 {on_both[0]}/2, br-dc01 {on_both[1]}/2")

    # Until the restored disk boots, a failure of the drill itself puts the original disk back: after
    # that, booting the old disk would bring a second copy of the same DC (a USN rollback), so
    # there is no automatic way back.
    t_fail, lost = time.time(), ""
    try:
        # 4. Failure: power cut, then the disk is gone.
        wait_task(api("POST", f"qemu/{DC['vmid']}/status/stop", [])["data"])
        set_config(DC["vmid"], delete="scsi0")
        d.event("FAILURE: hq-dc01 power cut, system disk lost (detached, kept as unused0 for rollback)")
        d.rpo_s = age_s(point[1], t_fail)
        lost = next((k for k, v in config(DC["vmid"]).items() if k.startswith("unused") and v == old_disk.split(",")[0]), "")
        if not d.check(bool(lost) and "scsi0" not in config(DC["vmid"]), "hq-dc01 has no system disk",
                f"old disk {old_disk.split(',')[0]} parked as {lost}"):
            raise RuntimeError("hq-dc01 has no system disk")

        # 5-7. New disk on the worker, published image written onto it.
        set_config(WORKER["vmid"], **{SLOT: f"local-lvm:{SIZE_GB},serial={SERIAL},discard=on,iothread=1,ssd=1"})
        new_vol = config(WORKER["vmid"])[SLOT].split(",")[0]
        rc, size = worker(f"for i in $(seq 30); do [ -b {DEV} ] && break; sleep 2; done; blockdev --getsize64 {DEV}")
        if not d.check(rc == 0 and size == str(SIZE_GB * 2**30), "new disk hot-plugged into the restore worker", f"{DEV}: {size} bytes"):
            raise RuntimeError("new disk hot-plugged into the restore worker")
        d.event("restore: Veeam publishes the restore point's disk to the worker (vPower NFS, read-only)")
        r = veeam(bkp, f"$rp = Get-VBRRestorePoint -Backup (Get-VBRBackup | Where-Object Name -like '{JOB}*') | Where-Object Id -eq '{point[0]}'; "
                       f"$s = Publish-VBRBackupDisk -RestorePoint $rp -AllowedIps '{WORKER['ip']}' -Reason 'DR drill: failed DC'; "
                       "$i = Get-VBRPublishedBackupDiskInfo -Session $s; \"session=$($s.Id)\"; \"server=$($i.ServerIps[0])\"; "
                       "\"disks=$(@($i.Disks).Count)\"; \"link=$($i.Disks[0].AccessLink)\"")
        export = "/" + r.get("link", "/").strip("/").split("/")[0]
        flat = MOUNT + "/" + "/".join(r.get("link", "").strip("/").split("/")[1:]).replace(".vmdk", "-flat.vmdk")
        if not d.check(r.get("disks") == "1" and r.get("link", "").endswith(".vmdk"), "disk published", f"{r.get('server')}:{r.get('link')}"):
            raise RuntimeError("disk published")
        t_copy = time.time()
        rc, out = worker(f"set -e; mount -t nfs -o ro,vers=3,nolock,tcp {r.get('server')}:{shlex.quote(export)} {MOUNT}; "
                         f"src={shlex.quote(flat)}; echo src_bytes=$(stat -c %s \"$src\"); "
                         f"dd if=\"$src\" of={DEV} bs=16M conv=sparse,fsync iflag=fullblock status=none; "
                         f"umount {MOUNT}; sfdisk --relocate gpt-bak-std {DEV} >/dev/null 2>&1; "
                         f"partprobe {DEV} || true; udevadm settle; echo parts=$(lsblk -nro FSTYPE {DEV} | grep -c .); "
                         f"sfdisk --verify {DEV} >/dev/null && echo gpt=ok", timeout=3600)
        copy_s = time.time() - t_copy
        out_kv = kv(out)
        src_gb = int(out_kv.get("src_bytes", 0)) / 2**30
        if not d.check(rc == 0 and out_kv.get("gpt") == "ok", "image written to the new disk, GPT valid",
                f"{src_gb:.1f} GiB in {copy_s:.0f} s ({src_gb * 1024 / max(copy_s, 1):.0f} MiB/s), {out_kv.get('parts')} file systems"
                + ("" if rc == 0 else f"; {out[-200:]}")):
            raise RuntimeError("image written to the new disk, GPT valid")
        veeam(bkp, f"Unpublish-VBRBackupDisk -Session (Get-VBRPublishedBackupDiskSession -Id '{r.get('session')}') | Out-Null")
        d.event(f"image written in {copy_s:.0f} s, publication removed")

        # 8. Move the disk from the worker to hq-dc01. Proxmox moves a disk between VMs only while the
        # source VM is stopped or the disk is detached (unusedN): the guest lets go of the device, the
        # API unplugs it, then reassigns the volume as hq-dc01's scsi0.
        dev_name = worker(f"basename $(readlink -f {DEV})")[1]
        worker(f"sync; echo 1 > /sys/block/{dev_name}/device/delete")
        set_config(WORKER["vmid"], delete=SLOT)
        src_key = next(k for k, v in config(WORKER["vmid"]).items() if k.startswith("unused") and v == new_vol)
        wait_task(api("POST", f"qemu/{WORKER['vmid']}/move_disk",
                      [("disk", src_key), ("target-vmid", str(DC["vmid"])), ("target-disk", "scsi0")])["data"], 600)
        new_vol = config(DC["vmid"])["scsi0"].split(",")[0]  # renamed to vm-201-disk-N
        # Same drive options as before (the companion repo's Terraform), same boot order.
        set_config(DC["vmid"], scsi0=",".join([new_vol] + old_disk.split(",")[1:]), boot=boot)
        new_cfg = config(DC["vmid"])
        if not d.check(new_cfg.get("scsi0", "").startswith(new_vol) and new_cfg.get("boot") == boot,
                       "new disk attached to hq-dc01 as its system disk",
                       f"scsi0 {new_vol} with the original drive options, boot {new_cfg.get('boot')}"):
            raise RuntimeError("new disk attached to hq-dc01")

        # 10. First boot: Directory Services Restore Mode. AD DS does not run there, so the copy
        # cannot replicate yet and rolling back is still safe. The console (here the guest agent,
        # as SYSTEM) marks the restore and takes the DC out of DSRM.
        d.event("hq-dc01 boots from the restored disk")
        wait_task(api("POST", f"qemu/{DC['vmid']}/status/start", [])["data"])
        wait_agent(DC["name"], DC["vmid"], 1800)
        st = kv(guest_ps(DSRM_STATE))
        if not d.check(st.get("safeboot") == "DsRepair" and st.get("ntds") == "Stopped",
                       "the restored DC boots into DSRM: AD DS cannot start before the restore is marked",
                       f"bcdedit safeboot = {st.get('safeboot') or 'none'}, NTDS {st.get('ntds')}"):
            raise RuntimeError("restored DC not in DSRM")
        d.event("hq-dc01 in DSRM: restore marked, safeboot removed, reboot")
        mk = kv(guest_ps(DSRM_MARK))
        if not d.check(mk.get("flag") == "1" and not mk.get("safeboot"),
                       "non-authoritative restore marked in DSRM ('Database restored from backup' = 1), normal boot next",
                       f"flag {mk.get('flag')}, safeboot {mk.get('safeboot') or 'removed'}"):
            raise RuntimeError("restore not marked")
    except Exception:
        rollback(old_disk, boot)
        raise

    # 11. Normal boot: AD DS starts, sees the flag, and rejoins the domain.
    for _ in range(120):
        try:
            if kv(guest_ps(DSRM_STATE)).get("boot") not in ("", st.get("boot")):
                break
        except Exception:  # the agent is gone while the VM reboots
            pass
        time.sleep(5)
    wait_port(DC["ip"], 5986, 1800)
    d.event("hq-dc01 rebooted normally and answers WinRM")
    dc = Win(DC["name"], DC["ip"], timeout=600)
    h, repl_a, repl_b, diag = {}, {}, {}, ""
    while time.time() - t_fail < RTO_TARGET_S:
        try:
            dc.ps(REPLICATE.replace("%SRC%", PARTNER["name"]))
            partner.ps(REPLICATE.replace("%SRC%", DC["name"]))
            h = kv(dc.ps(HEALTH.replace("%NAME%", DC["name"]).replace("%U1%", u_partner).replace("%U2%", u_local)))
            repl_a, repl_b = kv(dc.ps(SHOWREPL)), kv(partner.ps(SHOWREPL))
            diag = dc.ps(DCDIAG)
            if (h.get("users") == "2" and h.get("sysvol") == "2" and repl_a.get("failures") == "0"
                    and repl_b.get("failures") == "0" and "failed test" not in diag):
                break
        except Exception as exc:  # the DC refuses some calls while it initialises
            print(f"    (waiting: {str(exc)[:120]})", flush=True)
        time.sleep(20)
    d.rto_s = time.time() - t_fail
    d.event("hq-dc01 healthy: replicating, SYSVOL shared, dcdiag clean")

    ev = kv(dc.ps(r"""
$since = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
$ds = Get-WinEvent -FilterHashtable @{LogName='Directory Service'; StartTime=$since} -ErrorAction SilentlyContinue
$g = $ds | Where-Object Id -eq 1109 | Select-Object -First 1
"inv_event=$(if ($g) { "$($g.Id): " + ($g.Message -split "`n")[0] })"
$r = Get-WinEvent -FilterHashtable @{LogName='System'; Id=16654; StartTime=$since} -ErrorAction SilentlyContinue | Select-Object -First 1
"rid_event=$(if ($r) { "$($r.Id): " + ($r.Message -split "`n")[0] })"
"rollback=$(@($ds | Where-Object Id -eq 2095).Count)"
"notwritable=$((Get-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Services\NTDS\Parameters).'Dsa Not Writable')"
$f = Get-WinEvent -FilterHashtable @{LogName='DFS Replication'; StartTime=$since} -ErrorAction SilentlyContinue | Where-Object Id -in 4602, 4604, 4614
"dfsr=$(($f | Sort-Object TimeCreated | ForEach-Object Id | Select-Object -Unique) -join ',')"
"dhcp=$((Get-DhcpServerv4Failover).State)"
"""))
    d.check(bool(ev.get("inv_event")), "the DC detected the restore and changed its invocationID (Directory Service event 1109)",
            ev.get("inv_event", "")[:200] or "no event")
    d.check(h.get("invocation") not in ("", old_inv), "invocationID reset (the restored database is a new replication identity)",
            f"{old_inv[:8]}… -> {h.get('invocation', '')[:8]}…")
    # The image's RID pool had already issued a RID after the backup (to the post-backup user): it
    # must have been thrown away, so that no SID is handed out twice.
    rid = kv(dc.ps(RID_CHECK.replace("%NEW%", u_rid).replace("%OLD%", u_local)))
    d.check(bool(ev.get("rid_event")) and rid.get("dupes") == "1" and rid.get("new") != rid.get("old"),
            "RID pool invalidated (event 16654): a new user gets a SID nobody else has",
            f"{(ev.get('rid_event') or 'no 16654 event')[:120]}; RID of {u_rid} {rid.get('new')} vs {u_local} {rid.get('old')}, "
            f"{rid.get('dupes')} object with that SID")
    d.check(h.get("users") == "2", "AD changes since the backup are back (non-authoritative: replicated in from br-dc01)",
            f"{u_partner} (written on br-dc01) and {u_local} (written on hq-dc01 itself): {h.get('users')}/2")
    d.check(repl_a.get("failures") == "0" and repl_b.get("failures") == "0", "replication has no failures, both directions",
            f"hq-dc01 inbound {repl_a.get('failures')} over {repl_a.get('rows')} links, br-dc01 inbound {repl_b.get('failures')} over {repl_b.get('rows')}")
    d.check(ev.get("rollback") == "0" and not ev.get("notwritable"), "no USN rollback (no event 2095, database writable)",
            f"2095 events: {ev.get('rollback')}, 'Dsa Not Writable': {ev.get('notwritable') or 'absent'}")
    d.check(h.get("sysvol") == "2" and h.get("ready") == "1", "SYSVOL and NETLOGON shared (non-authoritative SYSVOL sync)",
            f"shares {h.get('sysvol')}/2, SysvolReady={h.get('ready')}, DFSR events {ev.get('dfsr') or 'none'}")
    diag_fail = re.findall(r"failed test (\w+)", diag)
    d.check(not diag_fail, "dcdiag: Advertising, Replications, FSMO, RID manager, NetLogons, SysVol, Services",
            "all passed" if not diag_fail else "failed: " + ", ".join(diag_fail))
    for _ in range(30):
        if ev.get("dhcp") == "Normal":
            break
        time.sleep(10)
        ev["dhcp"] = dc.ps("(Get-DhcpServerv4Failover).State")
    d.check(ev.get("dhcp") == "Normal", "DHCP failover with br-dc01 back to Normal", ev.get("dhcp", "?"))
    sc = member.ps(f"Test-ComputerSecureChannel -Server '{DC['name']}.{DOMAIN}'")
    d.check(sc == "True", "member server hq-fs01: secure channel against the restored DC", sc)

    d.event(f"backup after the restore: {JOB}")
    r = agent_backup(bkp, JOB)
    d.check(r.get("result") in ("Success", "Warning"), f"backup job '{JOB}' after the restore (chain continues)",
            f"{r.get('result')} in {r.get('seconds')} s")
    d.notes.append(f"RPO (image) is the restore point's age at the power cut. AD data lost: "
                   f"{2 - int(h.get('users', 0))} of 2 objects written after the backup: with a second DC, AD's own "
                   "replication brings back what the backup missed.")
    d.notes.append(f"Restore path: Veeam vPower NFS -> restore worker hq-san01 (dd) -> Proxmox API reassigns the disk; "
                   f"image copy {copy_s:.0f} s of the RTO.")

    # Clean up: drill users; the old disk only if the drill passed (else it stays for rollback).
    partner.ps(f"'{u_partner}', '{u_local}', '{u_rid}' | ForEach-Object {{ Remove-ADUser -Identity $_ -Server localhost -Confirm:$false }}")
    dc.ps(REPLICATE.replace("%SRC%", PARTNER["name"]))
    if d.failures == 0:
        set_config(DC["vmid"], delete=lost)
        d.event(f"old disk {old_disk.split(',')[0]} deleted, drill users removed")
    else:
        d.event(f"drill FAILED: old disk kept as {lost} on VM {DC['vmid']} for rollback "
                f"(stop the VM, detach scsi0, re-attach {lost} as scsi0)")
    return d.write(report_file)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
