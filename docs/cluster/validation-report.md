# Cluster validation report

`Test-Cluster` on hq-hv01 and hq-hv02, run by the `failover_cluster` role before it created hq-hvc01 (the role stops if any category fails). Parsed from the full HTML report, which stays on hq-hv01 at `C:\Windows\Cluster\Reports\hq-hvc01-validation.htm`.

- Validation run: 2026-11-29 21:43 (node time) - report generated 2026-12-01 01:36 +07 at commit `5d1a7fa`
- Result: **no failed category** - Hyper-V Configuration: Success, Inventory: Success, Network: Success, Storage: Success, System Configuration: Warning

## Tests

| Category | Test | Result |
| --- | --- | --- |
| Hyper-V Configuration | List Information About Servers Running Hyper-V | ✅ Success |
| Hyper-V Configuration | Validate Compatibility of Virtual Fibre Channel SANs for Hyper-V | ✅ Success |
| Hyper-V Configuration | Validate Hyper-V Memory Resource Pool Compatibility | ✅ Success |
| Hyper-V Configuration | Validate Hyper-V Network Resource Pool And Virtual Switch Compatibility | ✅ Success |
| Hyper-V Configuration | Validate Hyper-V Processor Resource Pool Compatibility | ✅ Success |
| Hyper-V Configuration | Validate Hyper-V Role Installed | ✅ Success |
| Hyper-V Configuration | Validate Hyper-V Storage Resource Pool Compatibility | ✅ Success |
| Hyper-V Configuration | Validate Matching Processor Manufacturers | ✅ Success |
| Inventory | List BIOS Information | ✅ Success |
| Inventory | List Environment Variables | ✅ Success |
| Inventory | List Fibre Channel Host Bus Adapters | ✅ Success |
| Inventory | List Host Guardian Service client configuration | ✅ Success |
| Inventory | List iSCSI Host Bus Adapters | ✅ Success |
| Inventory | List Memory Information | ✅ Success |
| Inventory | List Operating System Information | ✅ Success |
| Inventory | List Plug and Play Devices | ✅ Success |
| Inventory | List Running Processes | ✅ Success |
| Inventory | List SAS Host Bus Adapters | ✅ Success |
| Inventory | List Services Information | ✅ Success |
| Inventory | List Software Updates | ✅ Success |
| Inventory | List System Drivers | ✅ Success |
| Inventory | List System Information | ✅ Success |
| Inventory | List TPM Information | ✅ Success |
| Inventory | List Unsigned Drivers | ✅ Success |
| Network | List Network Metric Order | ✅ Success |
| Network | Validate Cluster Network Configuration | ✅ Success |
| Network | Validate IP Configuration | ✅ Success |
| Network | Validate Network Communication | ✅ Success |
| Network | Validate Switch Enabled Teaming Configurations | ✅ Success |
| Network | Validate Windows Firewall Configuration | ✅ Success |
| Network | Validiate QOS Settings Configuration | ✅ Success |
| Storage | List Disks | ✅ Success |
| Storage | List Disks To Be Validated | ✅ Success |
| Storage | Validate CSV Network Bindings | ✅ Success |
| Storage | Validate CSV Settings | ✅ Success |
| Storage | Validate Disk Access Latency | ✅ Success |
| Storage | Validate Disk Arbitration | ✅ Success |
| Storage | Validate Disk Failover | ✅ Success |
| Storage | Validate File System | ✅ Success |
| Storage | Validate Microsoft MPIO-based disks | ✅ Success |
| Storage | Validate Multiple Arbitration | ✅ Success |
| Storage | Validate SCSI device Vital Product Data (VPD) | ✅ Success |
| Storage | Validate SCSI-3 Persistent Reservation | ✅ Success |
| Storage | Validate Simultaneous Failover | ✅ Success |
| Storage | Validate Storage Spaces Persistent Reservation | ✅ Success |
| System Configuration | Validate Active Directory Configuration | ✅ Success |
| System Configuration | Validate All Drivers Signed | ✅ Success |
| System Configuration | Validate Memory Dump Settings | ✅ Success |
| System Configuration | Validate Operating System Edition | ✅ Success |
| System Configuration | Validate Operating System Installation Option | ✅ Success |
| System Configuration | Validate Operating System Version | ✅ Success |
| System Configuration | Validate Required Services | ✅ Success |
| System Configuration | Validate Same Processor Architecture | ✅ Success |
| System Configuration | Validate Software Update Levels | ⚠️ Warning |
| System Configuration | Validate System Drive Variable | ✅ Success |

## Warnings

- *Validate Software Update Levels*: the nodes are evaluation images that are not patched in this lab, so the test lists missing cumulative updates. Patching (for example cluster-aware updating) is out of scope here; a warning does not make a cluster unsupported.

## Cluster state now

- Nodes: hq-hv01 Up, hq-hv02 Up
- Address: 172.16.20.30 Online
- Quorum: Majority, witness Witness
- CSV: Online at C:\ClusterStorage\CSV, owner hq-hv01
- Networks:
  - iSCSI-A 172.16.50.0/255.255.255.0 role 0 Up
  - iSCSI-B 172.16.51.0/255.255.255.0 role 0 Up
  - LiveMigration 172.16.60.0/255.255.255.0 role 1 Up
  - Mgmt 172.16.20.0/255.255.255.0 role 3 Up
