# The provider exposes no `atime` or `recordsize` attribute, so those two properties
# stay live-only and unmanaged. Every dataset here is atime=OFF, recordsize=1M on
# the box; a plan will never show drift in them because tofu cannot see them.

resource "truenas_dataset" "media" {
  name        = "atlas/media"
  type        = "filesystem"
  compression = "off"
}

resource "truenas_dataset" "backups" {
  name        = "atlas/backups"
  type        = "filesystem"
  compression = "inherit"
}

resource "truenas_dataset" "frigate" {
  name        = "atlas/frigate"
  type        = "filesystem"
  compression = "inherit"
}

resource "truenas_dataset" "nvr" {
  name        = "atlas/nvr"
  type        = "filesystem"
  compression = "off"
  refquota    = 1099511627776
}

resource "truenas_dataset" "forgejo_packages" {
  name        = "atlas/forgejo-packages"
  type        = "filesystem"
  compression = "lz4"
}

resource "truenas_dataset" "renovate_cache" {
  name        = "atlas/renovate-cache"
  type        = "filesystem"
  compression = "lz4"
}
