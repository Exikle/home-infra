# Hestia

Hestia is a standalone NixOS host on the former Artemis node `ymir`. It runs Incus and the Home
Assistant OS (HAOS) virtual machine. The NixOS flake lives in `nix/`. Comin pulls and applies system
updates from Git. See [#3772](https://git.dcunha.io/exikle/home-infra/issues/3772) for open work.

For a fresh install, keep CSM on for video output and boot the USB stick from its UEFI entry.
Use `nixos-anywhere` to install. Follow the [install steps](../../nix/README.md#boot-the-usb-installer).

## Comin access

Comin fetches from Forgejo on Hestia at `ssh://git@10.10.99.24/Exikle/home-infra.git`.
Do not use `git.dcunha.io` here. On hestia, `systemd-resolved` followed the DNS alias for the IPv6
lookup (AAAA) to Frostlink's public address, where SSH timed out. See the LAN-side AAAA leak in
[Networking § VLANs](networking.md#vlans).

Set `auth.username = "git"`. Comin defaults to `comin` even if the URL says `git@`.
The private key at `/var/lib/comin/deploy-key` never leaves hestia. To rotate it, generate a new
key on hestia and replace the read-only deploy key in Forgejo with the new public key. See the
[deploy-key steps](../../nix/README.md#enable-updates-from-forgejo).

## Network and Incus

`eno1` is the trunk: it carries both tagged networks. `br-lab` uses `eno1.1099` and holds the host
address `10.10.99.204`. `br-iot` uses `eno1.1152` and has no host address.

The NixOS Incus module loads `br_netfilter`. Keep `net.bridge.bridge-nf-call-iptables`,
`net.bridge.bridge-nf-call-ip6tables` and `net.bridge.bridge-nf-call-arptables` at `0`. Traffic
that only crosses a bridge then bypasses the host firewall, which otherwise drops IoT IPv6 router
advertisements. See [firewalld#1235](https://github.com/firewalld/firewalld/issues/1235).
Do not enable Incus `security.ipv6_filtering` on the HAOS network cards. It blocks router
advertisements. If you add a managed Incus bridge with address forwards, restore the three kernel
settings to `1` and retest IoT IPv6.

Incus stores VM disks in the `default` btrfs pool. VMs use the host bridges, not an Incus-managed
bridge. Leave `boot.autostart` unset to restore the last VM state after a host reboot. The host
firewall allows the Incus UI on TCP `8443` from LAB only.

## Incus web UI

Open [incus.dcunha.io](https://incus.dcunha.io) on the LAN. This address uses Artemis
`internal-gateway` and is not public.

Hestia uses [ixui](https://github.com/xlmnxp/ixui), a pre-alpha web UI by xlmnxp, pinned in
[`nix/modules/services/incus.nix`](../../nix/modules/services/incus.nix). To restore the stock UI,
remove the `ui.package` assignment from that file.

The gateway verifies the connection to hestia with the self-signed certificate in ConfigMap
`incus-ca-cert`. If Incus regenerates `server.crt`, replace the certificate in that ConfigMap.

The UI uses Zitadel OIDC for sign-in. Only members of `app-admin` can sign in through the `incus`
client. Everyone who signs in gets full Incus access. You can still connect directly with a client
certificate at `10.10.99.204:8443`.

## Home Assistant OS

The VM is `haos`. To import its disk and create the VM, follow [HAOS VM](../../nix/README.md#haos-vm).

- `eth0` (`enp5s0` in HAOS) uses `br-lab` with MAC `02:48:41:4f:53:01`. Its static LAB address is
  `10.10.99.25/24`, with gateway and DNS server `10.10.99.1`. IPv6 is automatic.
- `eth1` (`enp6s0` in HAOS) uses `br-iot` with MAC `02:48:41:4f:53:02`. Its address is
  `10.10.152.30/24`, with no IPv4 gateway. The cluster pod owns `10.10.152.10`. IPv6 is automatic:
  the UCG supplies the IPv6 default route in its router advertisements.

This is a fresh Home Assistant installation. It runs next to the old Home Assistant in the Artemis
cluster, which still serves `hass.dcunha.io` and `home-assistant.dcunha.io`. The new one serves
`ha.dcunha.io` through `edge-gateway`, and its Gatus check reads `/manifest.json`.

Hestia provides the `homeassistant` database for the recorder on `10.10.99.204:5432`.
PostgreSQL allows only the VM's static LAB address to connect to this database over TCP.
The VM and host share `br-lab`, so the database connection does not use TLS.
The root-owned password file on hestia is `/var/lib/postgresql-secrets/homeassistant` with mode `0600`.
The VM reads the same password from `recorder_db_url` in its `secrets.yaml`.

Home Assistant trusts `X-Forwarded-For` from all six Artemis node addresses, `10.10.99.101`,
`.102`, `.103`, `.201`, `.202` and `.203`. `edge-gateway` can run on any node, and a request from
a node that is not on the list gets a 400 answer. Add the address of each new node in Settings,
System, Network. Home Assistant logs `A request from a reverse proxy was received from <ip>` when
a node is missing.

The HAOS kernel is built without `CONFIG_IPV6_ROUTE_INFO`, so it ignores route information in router
advertisements, and the `accept_ra_rt_info_*` sysctls do not exist on the VM. NetworkManager installs
the Thread routes from the same advertisements instead. The VM reaches Thread devices on `enp6s0`
with no sysctl change.

To shut the VM down, run `incus exec haos -- ha host shutdown` on hestia first. `incus stop haos`
does not work on this VM: it times out because the guest ignores the power-button request. When the
VM shows `STOPPED`, power off hestia. `boot.autostart` is `true`, so the VM starts again at boot.

### Staged migration

The old Home Assistant moves to the new one in stages. Each stage adds integrations to the new
one and keeps the old one running.

- Stage 0, done: HAOS with a static address, PostgreSQL recorder, `ha.dcunha.io`.
- Stage 1, done: cloud and read-only integrations that need no pairing on a screen.
- Stage 2, done: the three ESPHome devices. ESPHome allows more than one client, so both Home
  Assistants connect to each device.
- ESPHome dashboard: the ESPHome Device Builder add-on on the VM is now the dashboard. It reads
  `/mnt/data/supervisor/homeassistant/esphome`. The `esphome` app in the cluster stays until the
  retire stage.
- Stage 3, done: MQTT. The new Home Assistant is a second client of the cluster Mosquitto at
  `10.10.99.96:1883`, with no login. It reads the zigbee2mqtt devices through that broker, and
  zigbee2mqtt and Mosquitto did not change. Zigbee stays on the cluster Mosquitto until the retire
  stage.
- Stage 4A, done: the Matter Server add-on runs on its own fabric (`fabric_id 2`), so the old
  fabric is not touched. Its primary interface is `enp6s0` (IoT), set with
  `matter_server_args: ["--primary-interface", "enp6s0"]`. The Thread integration holds the
  preferred dataset copied from the old Home Assistant.
- Stage 4B, done: all 11 old Matter nodes are on both Home Assistant fabrics. The old server
  opened a commissioning window on each node. The new Home Assistant used `matter/commission`
  with `network_only`. The entity IDs match the old ones. Node 92 uses its last fabric slot.
  The two IKEA ALPSTUGA sensors are not part of the 11. They still need pairing codes from
  Apple Home. Use "Turn On Pairing Mode" in Apple Home to get each code.
- At the retire stage, remove the old fabric from each device, with the old server's `remove_node`
  or by removing that fabric from the device.
- Stage 5, done: the users `cass`, `leo` and `precilla`, the person pictures, the floors, areas
  and labels, and the minimal dashboard moved to the new Home Assistant. The users keep their old
  passwords. See the paragraph after this list.
- Stage 6, partial: the helpers, groups, switch wrappers, template, themes and blueprints moved.
  All four phones registered. Cass's tracker still reports `unknown`. `/home-minimal` is the
  system default and the only storage dashboard. The built-in Overview is hidden and admin-only.
  Seven Google Cast devices match the old names, entity IDs, areas, and labels. The Basement Guest
  TV uses a known host on the new server. The Living Room speaker is still missing. All three Wi-Fi
  temperature sensors need one Tuya cloud account link on the new server. See
  [#3802](https://git.dcunha.io/exikle/home-infra/issues/3802).
- Later stages: HomeKit and Frigate. The IoT address
  `10.10.152.10`, Mosquitto, zigbee2mqtt and matter-server stay with the old Home Assistant until
  those stages.

On 2026-12-12, the users moved with their old password hashes. This was one approved, unsupported
edit of `.storage/auth_provider.homeassistant` with Core stopped. The edit changed only the
`password` field of each moved user. The owner kept its own password. Create each user through the
supported API first, then stop Core and copy the hash, as in that one task. Do not repeat it for
other users without a new approval.

The minimal dashboard deploys from the Forgejo repo `Exikle/ha-minimal-dashboard`. Set `HA_URL` in
its `.env` to the VM, `http://10.10.99.25:8123`, and run `just deploy`, then `just dashboard`.

Entity IDs in the new Home Assistant match the old ones for the same device. Keep them equal, so
that the automations of the old one can move over without edits.

## Forgejo

### Current state

Hestia runs Forgejo 17.x on `10.10.99.24` on `br-lab`. At boot, `arping` tells the LAN which host owns this address.
Git SSH uses `sshd-git.service` on `10.10.99.24:22` with the old keys in `/var/lib/forgejo-hostkeys/`.
Admin SSH uses `sshd.service` on `10.10.99.204:22`. It waits for `network-online.target` so it does not bind before `br-lab` has the admin address.

Forgejo connects to the local PostgreSQL 19 database `forgejo` through `/run/postgresql`.
Peer authentication uses the Linux account to identify the client. The peer map gives Linux user `git` the PostgreSQL role `forgejo`.

Atlas exports the NFS share that Hestia mounts at `/var/lib/forgejo/data/packages`.
The `cleanup_packages` job runs at midnight, not at startup.
The [GitHub theme](https://github.com/whereareiam/forgejo-github-theme) is pinned to 1.8.0.
When you update Forgejo, make sure that the theme supports its major version.
Set the theme version and all three hashes together in `homelab.forgejo.githubTheme`.

### Operations

On Hestia, use `sudo systemctl restart forgejo.service` to restart Forgejo.
Read `sudo journalctl -u forgejo.service -u sshd-git.service -u postgresql.service` for service logs.
Use `sudo comin status` to see the built and deployed commits and store paths.
Use `sudo journalctl -u comin.service` for update logs.

### Migration history and rollback

Forgejo moved from container 105 on pantheon to Hestia on 2026-12-11.
On the first attempt, SSH read the rest of the copy script from standard input. No copy ran, and Hestia served stale repositories.
Forgejo also removed unreferenced package blobs from the Atlas copy at startup.
For the second attempt, `ssh -n` kept SSH from reading the script. The cutover moved package cleanup off startup and sent gratuitous ARP to update the LAN.

The PostgreSQL switch left out `lost_and_found`, `sqlite_stat1`, and corrupt `action_run_job` rows 292 and 298.
The private SQLite snapshots and the `lost_and_found` exports are in `/var/lib/forgejo-source-reference/`.
The original SQLite database stays at `/var/lib/forgejo/data/forgejo.db`.
The [migration scripts](../../scripts/hestia/forgejo-migration/) are reference tools, not host configuration.

Keep container 105 stopped with `link_down=1` and keep the SQLite copies through the rollback window.
Before any rollback, preserve new writes. The old copies do not contain writes to PostgreSQL.
On or after 2026-12-25, remove container 105, `forgejo.tf`, the Ansible Forgejo role, the snapshot job, and the SQLite copies.
See [#3800](https://git.dcunha.io/exikle/home-infra/issues/3800) for the cleanup and [#3772](https://git.dcunha.io/exikle/home-infra/issues/3772) for the host work.

## Test and land a network change

Before a network test, arm a reboot timer on hestia:

```sh
sudo systemd-run --on-active=10min --unit=hestia-safety-reboot systemctl reboot
```

Run `switch-to-configuration test` from the new build with `sudo systemd-run --no-block`.
The test does not change the boot default. If you lose access, the timer reboots to the last
bootable configuration. If the checks pass, stop `hestia-safety-reboot.timer` and confirm that
`systemctl list-units --all 'hestia-safety*'` shows no units.

Land `nix/` changes with signed direct pushes to `main`. See the signing rules in
[Commit Style](../instructions/commit-style.md#two-identity-signing-model). Comin pulls and deploys
from `main`.
