# Role `hyperv_node`

Turns a clone of the companion repo's `tpl-ws2022-core` into a Hyper-V cluster node
(issue #3), applied by `playbooks/nodes.yml`. The design is in
[docs/architecture.md](../../../docs/architecture.md), "NICs per Hyper-V node".

| Step | How |
| --- | --- |
| Adapter names | Each adapter is found by its **MAC address**, which Terraform fixes as `BC:24:11:03:<node>:<nic>`, and renamed `Mgmt`, `VM`, `iSCSI-A`, `iSCSI-B` or `LiveMigration` |
| Addresses | iSCSI A/B and LiveMigration get `<subnet>.<node octet>/24` with no gateway, are not registered in DNS, and have NetBIOS over TCP/IP off. Mgmt keeps the address from cloud-init |
| Roles | `Hyper-V`, `Failover-Clustering` and `Multipath-IO`, with their management tools. The node reboots when Hyper-V needs it |
| Domain | Joined to `corp.huylab.internal` in `OU=Servers,OU=HQ,OU=CORP` |
| VM switch | `vSwitch-VM`: external, on the `VM` adapter only, `AllowManagementOS = false` (the host has no address on it) |
| Clock | Offset to the PDC measured on every run, `w32tm /resync /force` above 2 s (pitfall 4) |
| Verify | The node's state is read back (adapter order, status and addresses, DNS registration, roles, domain, `vmms`, switches, clock offset) and asserted. Any drift fails the playbook |

Proof on the live lab:

- A second run reports `changed=0`.
- A drift test on hq-hv02 renamed an adapter and turned on DNS registration for iSCSI-A. The next
  run corrected exactly those two (`changed=2`), and the run after that was back to `changed=0`.

## Pitfalls found while building it

1. **`win_powershell` serialises output only two levels deep by default.** The adapter tables
   nested in the state object came back as strings, and the assertions failed with *object of
   type 'str' has no attribute 'name'*. The read task sets `depth: 4`.
2. **Naming by enumeration order is a guess.** On these clones, Windows' `Ethernet` to `Ethernet 5`
   happened to follow the Proxmox `net0` to `net4` order, but nothing guarantees it. A clone with a
   different PCI layout would silently swap the storage and live-migration networks. MACs are the
   contract between Terraform and Ansible.
3. **The VM switch must wait for the hypervisor.** `New-VMSwitch` fails until the reboot after
   the Hyper-V install, so the role reboots first and creates the switch last.
4. **Both nodes ran 42.7 min behind the domain, and w32time did not correct it.** The offset was
   the same on both nodes (2,561.3 s) and did not drift. Both reported *receiving valid time data*
   from hq-dc01 every few minutes, but the clock was not stepped, although the offset was far
   above `MaxAllowedPhaseOffset` (300 s). Root dispersion was 2,564 s. `w32tm /resync /force`
   stepped it at once. A reboot afterwards did not bring the offset back, so the trigger is not
   proven. The role now measures the offset to the PDC on every run (`w32tm /stripchart`), forces
   a resync above 2 s, and asserts that the offset is under 2 s. Kerberos fails above 5 min, and
   the cluster's authentication with it.
