# Hyper-V nodes (docs/architecture.md): nested on Proxmox with cpu host (ADR-0002), cloned from
# the companion repo's tpl-ws2022-core, configured and joined by Ansible (playbooks/nodes.yml).
# Five NICs on the HQ trunk; fixed MACs BC:24:11:03:<node>:<nic> so Ansible can name each
# adapter - Windows' enumeration order is not stable across clones.
locals {
  hyperv_nodes = {
    hq-hv01 = { vm_id = 301, octet = 31, n = "01" }
    hq-hv02 = { vm_id = 302, octet = 32, n = "02" }
  }
  # Order = net0..net4. net0 gets the static address from cloud-init; Ansible does the rest.
  hyperv_nics = [
    { name = "Mgmt", vlan = 20 },
    { name = "VM", vlan = 20 },
    { name = "iSCSI-A", vlan = 50 },
    { name = "iSCSI-B", vlan = 51 },
    { name = "LiveMigration", vlan = 60 },
  ]
}

module "hyperv_node" {
  source   = "git::https://github.com/phuochuyy/enterprise-ad-network-lab.git//terraform/modules/pve-vm?ref=43d6db5fb26a21c9ff0f13779753703b4953f238" # pve-vm v1.2.0
  for_each = local.hyperv_nodes

  name           = each.key
  vm_id          = each.value.vm_id
  node_name      = var.node_name
  description    = "Hyper-V node ${var.ad_domain} - cluster hq-hvc01, configured by Ansible"
  template_vm_id = var.ws2022_core_template_vm_id
  os_type        = "win11"
  cpu_type       = "host" # nested virtualization (ADR-0002)
  cpu_cores      = 2
  memory_mb      = 4096
  disks          = [{ interface = "scsi0", size_gb = 40 }]
  tags           = ["site-hq", "hyperv", "cluster-hq-hvc01"]

  network_devices = [for i, nic in local.hyperv_nics : {
    bridge      = var.hq_trunk
    vlan_id     = nic.vlan
    mac_address = format("BC:24:11:03:%s:%02d", each.value.n, i + 1)
  }]

  cloud_init = {
    type        = "configdrive2"
    ipv4_cidr   = "172.16.20.${each.value.octet}/24"
    gateway     = "172.16.20.1"
    dns_servers = ["172.16.20.11"] # hq-dc01: the domain exists already
  }

  on_boot       = false # started by scripts/lab-profile.sh cluster
  startup_order = 5
}

output "hyperv_nodes" {
  description = "Hyper-V node VMIDs by name."
  value       = { for k, m in module.hyperv_node : k => m.vm_id }
}
