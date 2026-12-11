# On cluster shares, mapall_user/group is `kubernetes` (uid 1000).
# Kopiur's mover identity depends on it. Changing it breaks on-disk ownership
# for apps that mount these shares.
#
# Cluster exports are limited to LAB. Each Talos node mounts from its own LAB
# address (verified 2026-09-23 from atlas's established :2049 connections), and
# 10.10.0.0/16 also covered the Guest and IoT VLANs.

locals {
  nfs_networks = ["10.10.99.0/24"]
}

resource "truenas_nfs_share" "media" {
  path         = "/mnt/atlas/media"
  comment      = "Media library and downloads"
  enabled      = true
  networks     = local.nfs_networks
  mapall_user  = "kubernetes"
  mapall_group = "kubernetes"
}

resource "truenas_nfs_share" "frigate" {
  path         = "/mnt/atlas/frigate"
  enabled      = true
  networks     = local.nfs_networks
  mapall_user  = "kubernetes"
  mapall_group = "kubernetes"
}

resource "truenas_nfs_share" "kopiur" {
  path         = "/mnt/atlas/Kopiur"
  comment      = "kopiur backup repository"
  enabled      = true
  networks     = local.nfs_networks
  mapall_user  = "kubernetes"
  mapall_group = "kubernetes"
}

resource "truenas_nfs_share" "forgejo_packages" {
  path          = "/mnt/atlas/forgejo-packages"
  comment       = "Forgejo packages on hestia"
  enabled       = true
  networks      = ["10.10.99.204/32"]
  maproot_user  = "root"
  maproot_group = "root"

  depends_on = [truenas_dataset.forgejo_packages]
}

resource "truenas_nfs_share" "renovate_cache" {
  path         = "/mnt/atlas/renovate-cache"
  comment      = "Renovate cache"
  enabled      = true
  networks     = local.nfs_networks
  mapall_user  = "kubernetes"
  mapall_group = "kubernetes"

  depends_on = [truenas_dataset.renovate_cache]
}
