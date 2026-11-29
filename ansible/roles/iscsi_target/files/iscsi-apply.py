#!/usr/bin/env python3
"""Apply the desired LIO iSCSI configuration from a JSON file, idempotently (role iscsi_target).

Desired state: block backstores, one target, one TPG with its portals, LUNs, and one ACL per
initiator with one-way CHAP and its mapped LUNs. Anything in the TPG that is not desired
(portals, LUNs, ACLs) is removed. Prints {"changed": bool} and saves the config for boot.

Usage: iscsi-apply.py <desired.json>
"""
import json
import sys

from rtslib_fb import LUN, TPG, BlockStorageObject, FabricModule, MappedLUN, NetworkPortal, NodeACL, RTSRoot, Target


def main(path: str) -> int:
    with open(path) as fh:
        want = json.load(fh)
    root = RTSRoot()
    before = json.dumps(root.dump(), sort_keys=True)

    objs = {so.name: so for so in root.storage_objects}
    for lun in want["luns"]:
        so = objs.get(lun["name"])
        if so is not None and so.udev_path != lun["device"]:
            so.delete()
            so = None
        if so is None:
            objs[lun["name"]] = BlockStorageObject(lun["name"], dev=lun["device"], write_back=False)

    tgt = Target(FabricModule("iscsi"), wwn=want["iqn"], mode="any")
    tpg = TPG(tgt, 1, mode="any")
    tpg.set_attribute("authentication", "1")
    tpg.set_attribute("generate_node_acls", "0")
    tpg.set_attribute("demo_mode_write_protect", "1")
    tpg.enable = True

    portals = {(p, 3260) for p in want["portals"]}
    for np in list(tpg.network_portals):
        if (np.ip_address, np.port) not in portals:
            np.delete()
    for ip, port in portals:
        NetworkPortal(tpg, ip, port, mode="any")

    luns = {}
    for idx, lun in enumerate(want["luns"]):
        existing = next((l for l in tpg.luns if l.lun == idx), None)
        if existing is not None and existing.storage_object.name != lun["name"]:
            existing.delete()
            existing = None
        luns[idx] = existing or LUN(tpg, lun=idx, storage_object=objs[lun["name"]])
    for l in list(tpg.luns):
        if l.lun not in luns:
            l.delete()

    acls = {a["iqn"]: a for a in want["acls"]}
    for acl in list(tpg.node_acls):
        if acl.node_wwn not in acls:
            acl.delete()
    for iqn, a in acls.items():
        acl = NodeACL(tpg, iqn, mode="any")
        if acl.chap_userid != a["user"]:
            acl.chap_userid = a["user"]
        if acl.chap_password != a["password"]:
            acl.chap_password = a["password"]
        mapped = {m.mapped_lun for m in acl.mapped_luns}
        for idx, l in luns.items():
            if idx not in mapped:
                MappedLUN(acl, idx, l)

    after = json.dumps(root.dump(), sort_keys=True)
    changed = before != after
    if changed:
        root.save_to_file()
    print(json.dumps({"changed": changed}))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
