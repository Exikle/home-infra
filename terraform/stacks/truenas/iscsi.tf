# The camera NVR records to this LUN. Its NFS client is UDP-only and atlas serves NFS
# over TCP only, so iSCSI is the one network disk it can use.

# Portal 1 already existed on atlas (0.0.0.0:3260) and was imported.
resource "truenas_iscsi_portal" "all" {
  listen = [{ ip = "0.0.0.0" }]
}

resource "truenas_zvol" "nvr" {
  name        = "atlas/nvr"
  volsize     = 1099511627776
  compression = "off"
}

resource "truenas_iscsi_extent" "nvr" {
  name = "nvr"
  type = "DISK"
  disk = "zvol/${truenas_zvol.nvr.name}"
}

resource "truenas_iscsi_target" "nvr" {
  name          = "nvr"
  auth_networks = ["10.10.62.10/32"]
  groups        = [{ portal = truenas_iscsi_portal.all.id }]
}

resource "truenas_iscsi_targetextent" "nvr" {
  target = truenas_iscsi_target.nvr.id
  extent = truenas_iscsi_extent.nvr.id
  lunid  = 0
}
