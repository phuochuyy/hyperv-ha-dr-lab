# Role `restore_worker`

Makes hq-san01 the **restore worker** of the DR drills (issue #9), applied by
`playbooks/backup.yml`. It is needed when a Proxmox VM that was backed up with Veeam Agent is
restored like a replacement server, as in the failed-DC drill:

1. Veeam publishes the backup's disks read-only over its vPower NFS (`Publish-VBRBackupDisk`),
   to the worker's address only.
2. The Proxmox API hot-plugs a new, empty disk into the worker.
3. The worker writes the published image onto that disk.
4. The Proxmox API moves the disk to the failed VM.

The worker needs no Veeam credentials and the Veeam server needs no access to it. The host gets
only an NFS client.

| Step | How |
| --- | --- |
| NFS client | `nfs-common` |
| rpcbind | Masked: nfs-common pulls it in and it listens on every interface, the iSCSI fabrics included. An NFSv3 mount with `nolock` asks the server's portmapper, not a local one |
| Mount point | `restore_worker_mount` (`/mnt/veeam-publish`), root only |
| Verify | Nothing listens on port 111 |

Why hq-san01? It is the one Linux server of this repo on VLAN 20 that is running in every
profile the drills use. Writing a 40 GB image is a short, one-off job for it.
