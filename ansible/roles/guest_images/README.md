# Role `guest_images`

Stages the guest images for the cluster on **hq-san01** (issue #6), applied by
`playbooks/workloads.yml`.

| Step | How |
| --- | --- |
| Image | The official Ubuntu 24.04 cloud image, downloaded with its **SHA256 checksum verified**, grown to 10 GB and converted to a dynamic **VHDX** (`qemu-img`). It is rebuilt only when the source changes |
| Seeds | One NoCloud seed ISO per guest (`cloud-localds`). It holds the hostname, the `ansible` user with the lab public key, a static address matched by the guest's fixed MAC, and a **180 s disk timeout** |
| Server | `lab-images-http.service`: Python's HTTP server, read-only, as `nobody`, bound to hq-san01's VLAN 20 address only. The Proxmox host cannot reach it (the firewall allows the host only the management ports) |

The 180 s disk timeout is the guest's side of the storage design. A storage path failover
holds I/O for about 24 s ([report](../../../docs/storage/path-failover-report.md)), close to the
kernel's default 30 s SCSI timeout. Vendors raise the guest timeout for SAN-backed VMs for this
reason. The udev rule applies it to every SCSI disk, and `runcmd` applies it on the first boot.

The seeds carry only public data (a public key, addresses), so serving them read-only on the
server VLAN exposes nothing secret.
