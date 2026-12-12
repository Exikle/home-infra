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
  `10.10.152.30/24` and `10.10.152.10/24`, with no IPv4 gateway. Both addresses answer from the same
  MAC. The old cluster pod used `10.10.152.10` until 2026-12-12. IPv6 is automatic: the UCG supplies
  the IPv6 default route in its router advertisements.

This Home Assistant is the live one. It serves `ha.dcunha.io`, `hass.dcunha.io` and
`home-assistant.dcunha.io` through `edge-gateway`. The first name has the ResourceSet input in
`kube/clusters/artemis/apps/external-endpoints/services/app/home-assistant/inputs.yaml`. The other
two names are one HTTPRoute, `aliases.yaml` in the same folder. The Gatus check reads
`https://ha.dcunha.io/manifest.json`. The cluster Home Assistant is at zero replicas, with its
volume kept for rollback (§ Rollback until 2026-12-25).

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
- Stage 3, done, then replaced by the final cutover (below): the new Home Assistant first read the
  cluster Mosquitto at `10.10.99.96:1883`.
- Stage 4A, done: the Matter Server add-on runs on its own fabric (`fabric_id 2`), so the old
  fabric is not touched. Its primary interface is `enp6s0` (IoT), set with
  `matter_server_args: ["--primary-interface", "enp6s0"]`. The Thread integration holds the
  preferred dataset copied from the old Home Assistant.
- Stage 4B, done: all 11 old Matter nodes are on both Home Assistant fabrics. The old server
  opened a commissioning window on each node. The new Home Assistant used `matter/commission`
  with `network_only`. The entity IDs match the old ones. Node 92 uses its last fabric slot.
  The two IKEA ALPSTUGA sensors are not part of the 11. They still need pairing codes from
  Apple Home. Use "Turn On Pairing Mode" in Apple Home to get each code.
- Stage 4C, done 2026-12-12: the old fabric is gone from all 11 shared devices. Each removal used
  `remove_node` on the old server, one node at a time, and a read of the fabrics on the new server
  after each one. The cluster Matter server is at zero replicas.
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
- Stage 7, done 2026-12-12: the final cutover, described next.

### Final cutover (2026-12-12)

- Mosquitto runs as the HAOS add-on `core_mosquitto`, port 1883 only. It has three logins:
  `zigbee2mqtt`, `frigate` and `homebridge`. Each login is two fields,
  `MQTT_<NAME>_USERNAME` and `MQTT_<NAME>_PASSWORD`, in the 1Password item `home-assistant` in the
  `artemis` vault. Home Assistant uses its own add-on login through Supervisor discovery. The
  add-on refuses anonymous clients.
- Artemis reaches the broker at `mosquitto.external-endpoints.svc.cluster.local:1883`. This is a
  headless Service and an EndpointSlice for `10.10.99.25:1883`, in
  `kube/clusters/artemis/apps/external-endpoints/services/app/mosquitto/`. Its Gatus name is
  `mosquitto-hestia`, because Gatus rejects two endpoints with the same name and group.
- Zigbee2MQTT runs as the add-on `45df7312_zigbee2mqtt` (repository
  `https://github.com/zigbee2mqtt/hassio-zigbee2mqtt`), with its data in
  `/mnt/data/supervisor/homeassistant/zigbee2mqtt`. It uses the same network as before: IEEE
  `0x00124b002f8e4bd7`, PAN `0x5be9`, extended PAN `0cb4849cabb75d2c`, channel 11, through the
  coordinator at `tcp://10.10.152.90:6638`. The add-on has `boot: auto` and its watchdog on. The
  coordinator takes one client. Never run the cluster copy and the add-on together. Before you
  scale the cluster `zigbee` up for a rollback, set `boot` to `manual` and stop the add-on.
- Frigate stays in the cluster. It publishes to the new broker with its own login.
- The names `hass.dcunha.io` and `home-assistant.dcunha.io` go to the VM. The IoT address
  `10.10.152.10` is a second address on `enp6s0`, next to `10.10.152.30`.
- Homebridge uses the new broker. Its MQTT block in `config.json` points at
  `mosquitto.external-endpoints.svc.cluster.local:1883`. The cluster Mosquitto is at zero replicas.
  Its volume, its `SnapshotSchedule` and its LoadBalancer address `10.10.99.96` stay, and its
  Gatus check is off.
- The cluster ESPHome is at zero replicas. The add-on Device Builder on the VM is the dashboard.
  The three devices use the native API, not MQTT. Removing the app from Flux would also delete its
  kopiur `SnapshotSchedule` and the old backups that it owns, so the app stays at zero replicas.
- The two IKEA ALPSTUGA sensors (Matter nodes 12 and 13) are on the new fabric only. They were
  unavailable before and after the cutover.

### Rollback until 2026-12-25

Do these in order. Each one assumes the earlier steps are done.

1. Old Home Assistant: on HAOS, run `ha network update enp6s0 --ipv4-method static
   --ipv4-address 10.10.152.30/24` first, so that `10.10.152.10` is free. Then undo the commit
   `feat(home-assistant): serve hass and home-assistant names from hestia` with a tested revert, and
   scale `sts/home-assistant` to 1 with `mise run --yes //kube/clusters/artemis:scale-workload
   home-automation sts/home-assistant 1`. The old Home Assistant has none of the automations that
   moved. Do not turn on its HomeKit bridges while the VM advertises the same ones.
2. Zigbee: set the add-on to manual start with the Supervisor option `boot: manual`, then stop it
   with `ha apps stop 45df7312_zigbee2mqtt`, and wait until it is stopped.
   Then revert `chore(zigbee): stop the cluster coordinator client and its watchdog`, scale
   `sts/zigbee` to 1, and check that its log shows `started (resumed)`. Only then turn the
   watchdog back on. Copy `database.db`, `state.json` and `coordinator_backup.json` back from the
   add-on folder first, because the add-on has newer state than the cluster volume.
3. Frigate and the HA MQTT entry: first revert `chore(mosquitto): stop the cluster broker` and
   make sure that `sts/mosquitto` runs one pod. Then revert
   `feat(frigate): publish to the hestia broker with a login`. Reconfigure the MQTT entry on the VM
   to `10.10.99.96:1883`. Homebridge needs the old broker address `mosquitto:1883` in its
   `zigbee2mqtt` block as well. The file `config.json.pre-haos-mqtt` on its volume holds the old
   block.
4. Matter: the old fabric is removed from each device in this cutover. A volume restore does not put
   it back. To use the old server again, open a commissioning window on each device from the new
   Home Assistant and add the device to the old server with a new code.
5. After 2026-12-25, follow the cleanup issue that the cutover filed.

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
