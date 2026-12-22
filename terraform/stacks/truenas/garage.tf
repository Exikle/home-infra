# Garage: single-node S3 for the barman backups of both clusters (#3977).
# A custom app rather than the community catalog app, to run the newest Garage release.
# S3 is published on 3900 and reached as garage.dcunha.io through the Artemis
# external-endpoints. The admin API (3903) is bound to the LAN only and never routed.
# Secrets come from the 1Password item `garage` (vault infrastructure) through the
# write-only overlay, so they never land in state. Bump the version to re-send them.

variable "garage_rpc_secret" {
  type      = string
  sensitive = true
}

variable "garage_admin_token" {
  type      = string
  sensitive = true
}

variable "garage_metrics_token" {
  type      = string
  sensitive = true
}

resource "truenas_dataset" "garage" {
  name        = "atlas/garage"
  type        = "filesystem"
  compression = "lz4"
}

# LMDB metadata: small random writes.
resource "truenas_dataset" "garage_meta" {
  name        = "atlas/garage/meta"
  type        = "filesystem"
  compression = "lz4"
  recordsize  = "16K"

  depends_on = [truenas_dataset.garage]
}

# Data blocks are 1 MiB (Garage block_size), matching the pool recordsize.
resource "truenas_dataset" "garage_data" {
  name        = "atlas/garage/data"
  type        = "filesystem"
  compression = "lz4"

  depends_on = [truenas_dataset.garage]
}

resource "truenas_filesystem_permissions" "garage" {
  for_each = {
    meta = "/mnt/atlas/garage/meta"
    data = "/mnt/atlas/garage/data"
  }

  path      = each.value
  uid       = 568
  gid       = 568
  mode      = "700"
  recursive = true

  depends_on = [truenas_dataset.garage_meta, truenas_dataset.garage_data]
}

locals {
  garage_config = <<-EOT
    metadata_dir = "/var/lib/garage/meta"
    data_dir = "/var/lib/garage/data"
    db_engine = "lmdb"
    metadata_auto_snapshot_interval = "6h"
    replication_factor = 1
    compression_level = 1

    rpc_bind_addr = "[::]:3901"
    rpc_public_addr = "127.0.0.1:3901"

    [s3_api]
    s3_region = "garage"
    api_bind_addr = "[::]:3900"
    root_domain = ".garage.dcunha.io"

    [admin]
    api_bind_addr = "[::]:3903"
  EOT
}

resource "truenas_app" "garage" {
  name       = "garage"
  custom_app = true
  running    = true

  custom_compose_config_string = yamlencode({
    configs = {
      garage_toml = { content = local.garage_config }
    }
    services = {
      garage = {
        image   = "dxflrs/garage:v2.6.0@sha256:4b5a318fc9fe2fbec5d3af590eeafe05d83492e6411266fa0b9e215c20264013"
        user    = "568:568"
        restart = "unless-stopped"
        configs = [{ source = "garage_toml", target = "/etc/garage.toml" }]
        ports = [
          "3900:3900",
          "10.10.99.100:3903:3903",
        ]
        volumes = [
          "/mnt/atlas/garage/meta:/var/lib/garage/meta",
          "/mnt/atlas/garage/data:/var/lib/garage/data",
        ]
      }
    }
  })

  custom_compose_config_string_wo = yamlencode({
    services = {
      garage = {
        environment = {
          GARAGE_RPC_SECRET    = var.garage_rpc_secret
          GARAGE_ADMIN_TOKEN   = var.garage_admin_token
          GARAGE_METRICS_TOKEN = var.garage_metrics_token
        }
      }
    }
  })
  custom_compose_config_string_wo_version = 1

  depends_on = [truenas_filesystem_permissions.garage]
}
