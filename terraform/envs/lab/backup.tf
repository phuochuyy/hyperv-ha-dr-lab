# Backup (ADR-0004): the Veeam server and its hardened repository, configured by Ansible
# (playbooks/backup.yml). Fixed MACs BC:24:11:03:<host>:<nic>, as for the other hosts.
#
# The Veeam installer ISO is not attached here: the module's CD-ROM shares ide2 with the
# cloud-init drive. Role veeam_server attaches the owner's ISO on ide3 through the Proxmox API for
# the installation and removes it afterwards.

# hq-bkp01: Veeam Backup & Replication CE (server, console, proxy) on Windows Server 2022 with the
# Desktop Experience. 6 GB is below Veeam 13's documented 16 GB minimum: a lab deviation sized
# for five workloads and one concurrent job (docs/architecture.md, "RAM budget").
module "veeam_server" {
  source = "git::https://github.com/phuochuyy/enterprise-ad-network-lab.git//terraform/modules/pve-vm?ref=43d6db5fb26a21c9ff0f13779753703b4953f238" # pve-vm v1.2.0

  name           = "hq-bkp01"
  vm_id          = 321
  node_name      = var.node_name
  description    = "Veeam Backup & Replication CE - configured by Ansible"
  template_vm_id = var.ws2022_desktop_template_vm_id
  os_type        = "win11"
  cpu_cores      = 4
  memory_mb      = 6144
  # No ballooning: during jobs Veeam commits up to 7.9 GB, and squeezed to its 5 GB floor it starved a
  # job thread for 15 min (capacity run ab-zram, companion ADR-0006). The backup server is critical
  # whenever a job runs, so it keeps all of its RAM.
  memory_min_mb = 0
  disks         = [{ interface = "scsi0", size_gb = 80 }]
  tags          = ["site-hq", "backup"]

  network_devices = [
    { bridge = var.hq_trunk, vlan_id = 20, mac_address = "BC:24:11:03:21:01" },
  ]

  cloud_init = {
    type        = "configdrive2"
    ipv4_cidr   = "172.16.20.51/24"
    gateway     = "172.16.20.1"
    dns_servers = ["172.16.20.11"]
  }

  on_boot       = false # started by scripts/lab-profile.sh backup
  startup_order = 7
}

# hq-bkr01: Veeam hardened repository. Ubuntu with the backups on a separate XFS (reflink) disk;
# single-use credentials, no other role on the host.
module "hardened_repo" {
  source = "git::https://github.com/phuochuyy/enterprise-ad-network-lab.git//terraform/modules/pve-vm?ref=43d6db5fb26a21c9ff0f13779753703b4953f238" # pve-vm v1.2.0

  name           = "hq-bkr01"
  vm_id          = 322
  node_name      = var.node_name
  description    = "Veeam hardened repository (immutable) - configured by Ansible"
  template_vm_id = var.ubuntu_template_vm_id
  os_type        = "l26"
  bios           = "seabios"
  cpu_cores      = 2
  memory_mb      = 1536
  memory_min_mb  = 1024 # ballooning floor: transport service only
  disks = [
    { interface = "scsi0", size_gb = 16 },
    { interface = "scsi1", size_gb = 120 }, # XFS, reflink: the backup files
  ]
  tags = ["site-hq", "backup"]

  network_devices = [
    { bridge = var.hq_trunk, vlan_id = 20, mac_address = "BC:24:11:03:22:01" },
  ]

  cloud_init = {
    type        = "nocloud"
    ipv4_cidr   = "172.16.20.52/24"
    gateway     = "172.16.20.1"
    dns_servers = ["172.16.20.11"]
    dns_domain  = var.ad_domain
    username    = "ansible"
    ssh_keys    = var.lab_ssh_public_key == "" ? [] : [trimspace(var.lab_ssh_public_key)]
  }

  on_boot       = false # started by scripts/lab-profile.sh backup
  startup_order = 6
}

# br-bkr01: the off-site copy (issue #25, 3-2-1-1-0) - a second hardened repository at the Branch
# site, VLAN 120, reached from HQ through the site-to-site tunnel (companion repo: firewall rules
# and a 200 Mbit/s shaper for this flow only). Built like hq-bkr01; its clock comes from br-fw01.
module "offsite_repo" {
  source = "git::https://github.com/phuochuyy/enterprise-ad-network-lab.git//terraform/modules/pve-vm?ref=43d6db5fb26a21c9ff0f13779753703b4953f238" # pve-vm v1.2.0

  name           = "br-bkr01"
  vm_id          = 323
  node_name      = var.node_name
  description    = "Veeam hardened repository, off-site copy at Branch (immutable) - configured by Ansible"
  template_vm_id = var.ubuntu_template_vm_id
  os_type        = "l26"
  bios           = "seabios"
  cpu_cores      = 2
  memory_mb      = 1536
  memory_min_mb  = 1024 # ballooning floor: transport service only, like hq-bkr01
  disks = [
    { interface = "scsi0", size_gb = 16 },
    { interface = "scsi1", size_gb = 120 }, # XFS, reflink: the copies (thin on the host)
  ]
  tags = ["site-branch", "backup"]

  network_devices = [
    { bridge = var.branch_trunk, vlan_id = 120, mac_address = "BC:24:11:03:23:01" },
  ]

  cloud_init = {
    type        = "nocloud"
    ipv4_cidr   = "172.17.20.52/24"
    gateway     = "172.17.20.1"
    dns_servers = ["172.17.20.11"]
    dns_domain  = var.ad_domain
    username    = "ansible"
    ssh_keys    = var.lab_ssh_public_key == "" ? [] : [trimspace(var.lab_ssh_public_key)]
  }

  on_boot       = false # started by scripts/lab-profile.sh (dr, full)
  startup_order = 6
}

output "backup" {
  description = "Backup VMIDs by name."
  value = {
    (module.veeam_server.name)  = module.veeam_server.vm_id
    (module.hardened_repo.name) = module.hardened_repo.vm_id
    (module.offsite_repo.name)  = module.offsite_repo.vm_id
  }
}
