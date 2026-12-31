# TrueNAS 25.10 has no LLDP service and a read-only /usr, so lldpd runs as a custom app.
# The host is named truenas.local; only the LLDP advertisement is renamed to atlas.
# The compose string is write-only in the provider: a change here is applied, but drift on
# atlas is not detected.
resource "truenas_app" "lldpd" {
  name       = "lldpd"
  custom_app = true
  running    = true

  custom_compose_config_string = yamlencode({
    services = {
      lldpd = {
        image        = "ghcr.io/lldpd/lldpd:1.0.23@sha256:cec30dd15b04e15605ba03155f4bff217c61e923b9bb9e8e346d432ceba64b4d"
        entrypoint   = ["/bin/sh", "-c"]
        command      = ["echo 'configure system hostname atlas.dcunha.io' > /etc/lldpd.d/atlas.conf && exec lldpd -d -I enp4s0 -m '10.10.99.*'"]
        network_mode = "host"
        cap_add      = ["NET_ADMIN", "NET_RAW"]
        restart      = "unless-stopped"
        volumes      = ["/etc/os-release:/etc/os-release:ro"]
      }
    }
  })
}

# The image runs as nobody, which cannot open the disks.
resource "truenas_app" "smartctl_exporter" {
  name       = "smartctl-exporter"
  custom_app = true
  running    = true

  custom_compose_config_string = yamlencode({
    services = {
      smartctl-exporter = {
        image        = "quay.io/prometheuscommunity/smartctl-exporter:v0.14.0@sha256:cfe22c36d7d2fac48ebf619707305acb65eb0fb670656eb80f356e606d782bc1"
        command      = ["--web.listen-address=10.10.99.100:9633"]
        user         = "0:0"
        cap_drop     = ["ALL"]
        cap_add      = ["SYS_RAWIO"]
        security_opt = ["no-new-privileges"]
        # sd disks (block majors 8 and 65) and their sg devices (char major 21)
        device_cgroup_rules = ["b 8:* r", "b 65:* r", "c 21:* r"]
        network_mode        = "host"
        restart             = "unless-stopped"
        volumes             = ["/dev:/dev:ro", "/run/udev:/run/udev:ro"]
      }
    }
  })
}

resource "truenas_app" "node_exporter" {
  name       = "node-exporter"
  custom_app = true
  running    = true

  custom_compose_config_string = yamlencode({
    services = {
      node-exporter = {
        image = "quay.io/prometheus/node-exporter:v1.13.1@sha256:011e2d12c5bff759b90804bda642664775d7b4b127bf5148539bb82d3f590bb7"
        command = [
          "--path.rootfs=/host",
          "--web.listen-address=10.10.99.100:9100",
          "--collector.filesystem.mount-points-exclude=^/(dev|proc|sys|run|audit|var/lib/docker/.+|mnt/\\.ix-apps/.+)($$|/)",
        ]
        network_mode = "host"
        pid          = "host"
        restart      = "unless-stopped"
        volumes      = ["/:/host:ro,rslave"]
      }
    }
  })
}
