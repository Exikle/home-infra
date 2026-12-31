variable "exporter_password" {
  type        = string
  description = "Password of the read-only metrics login. Supplied from 1Password via secrets.env."
  sensitive   = true
  nullable    = false

  validation {
    condition     = length(trimspace(var.exporter_password)) > 0
    error_message = "The exporter password must not be empty."
  }
}

# The built-in `read` group can also reboot the switch and read its secrets.
resource "routeros_system_user_group" "exporter" {
  name = "exporter"
  policy = [
    "api",
    "read",
    "!ftp",
    "!local",
    "!password",
    "!policy",
    "!reboot",
    "!rest-api",
    "!romon",
    "!sensitive",
    "!sniff",
    "!ssh",
    "!telnet",
    "!test",
    "!web",
    "!winbox",
    "!write",
  ]
}

# The Artemis nodes, because pods leave the cluster with their node's address.
resource "routeros_system_user" "exporter" {
  name  = "mktxp"
  group = routeros_system_user_group.exporter.name
  address = join(",", [
    "10.10.99.101/32",
    "10.10.99.102/32",
    "10.10.99.103/32",
    "10.10.99.201/32",
    "10.10.99.202/32",
    "10.10.99.203/32",
  ])
  password = var.exporter_password
}
