# iSCSI target hq-san01 (ADR-0003): Ubuntu from the companion repo's tpl-ubuntu-2404, LIO on a
# separate data disk, one portal per storage fabric. Configured by Ansible (playbooks/storage.yml).
# Fixed MACs BC:24:11:03:11:<nic> - Ansible addresses the fabric NICs by MAC (netplan match).
module "san" {
  source = "git::https://github.com/phuochuyy/enterprise-ad-network-lab.git//terraform/modules/pve-vm?ref=43d6db5fb26a21c9ff0f13779753703b4953f238" # pve-vm v1.2.0

  name           = "hq-san01"
  vm_id          = 311
  node_name      = var.node_name
  description    = "iSCSI target for cluster hq-hvc01 - configured by Ansible"
  template_vm_id = var.ubuntu_template_vm_id
  os_type        = "l26"
  bios           = "seabios"
  cpu_cores      = 1
  memory_mb      = 1024
  disks = [
    { interface = "scsi0", size_gb = 16 },
    { interface = "scsi1", size_gb = 60 }, # LVM volume group for the LUNs
  ]
  tags = ["site-hq", "storage", "cluster-hq-hvc01"]

  network_devices = [
    { bridge = var.hq_trunk, vlan_id = 20, mac_address = "BC:24:11:03:11:01" }, # Mgmt
    { bridge = var.hq_trunk, vlan_id = 50, mac_address = "BC:24:11:03:11:02" }, # iSCSI A
    { bridge = var.hq_trunk, vlan_id = 51, mac_address = "BC:24:11:03:11:03" }, # iSCSI B
  ]

  cloud_init = {
    type        = "nocloud"
    ipv4_cidr   = "172.16.20.41/24"
    gateway     = "172.16.20.1"
    dns_servers = ["172.16.20.11"]
    dns_domain  = var.ad_domain
    username    = "ansible"
    ssh_keys    = var.lab_ssh_public_key == "" ? [] : [trimspace(var.lab_ssh_public_key)]
  }

  on_boot       = false # started by scripts/lab-profile.sh cluster
  startup_order = 4     # before the nodes
}

output "san" {
  description = "iSCSI target VMID."
  value       = module.san.vm_id
}
