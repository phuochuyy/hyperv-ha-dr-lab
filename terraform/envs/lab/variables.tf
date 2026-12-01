variable "pve_endpoint" {
  description = "Proxmox API endpoint."
  type        = string
  default     = "https://127.0.0.1:8006/"
}

variable "pve_insecure" {
  description = "Skip TLS verification. True only because the lab talks to the host's self-signed cert over loopback."
  type        = bool
  default     = true
}

variable "node_name" {
  description = "Proxmox node name."
  type        = string
  default     = "pve"
}

variable "ws2022_core_template_vm_id" {
  description = "VMID of the companion repo's Windows Server 2022 Core template (tpl-ws2022-core)."
  type        = number
  default     = 9001
}

variable "hq_trunk" {
  description = "HQ VLAN-aware trunk bridge, created by the companion repo (enterprise-ad-network-lab)."
  type        = string
  default     = "vmbr10"
}

variable "branch_trunk" {
  description = "Branch VLAN-aware trunk bridge, created by the companion repo (enterprise-ad-network-lab)."
  type        = string
  default     = "vmbr20"
}

variable "ad_domain" {
  description = "AD DNS domain of the companion repo."
  type        = string
  default     = "corp.huylab.internal"
}

variable "ubuntu_template_vm_id" {
  description = "VMID of the companion repo's Ubuntu 24.04 template (tpl-ubuntu-2404)."
  type        = number
  default     = 9004
}

variable "lab_ssh_public_key" {
  description = "Lab automation public key for cloud-init users; scripts/tf.sh reads ~/.config/lab/id_ed25519.pub."
  type        = string
  default     = ""
}

variable "ws2022_desktop_template_vm_id" {
  description = "VMID of the companion repo's Windows Server 2022 Desktop Experience template (tpl-ws2022-desktop)."
  type        = number
  default     = 9002
}
