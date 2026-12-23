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

`eno1` is the onboard Intel NIC (e1000e). On 2026-12-22 it logged `Detected Hardware Unit Hang` every
2 seconds and stopped sending, which took hestia and Forgejo off the network until a reboot. This is a
known e1000e fault that TCP segmentation offload sets off. The `eno1-offload` unit in
`nix/hosts/hestia/configuration.nix` runs `ethtool -K eno1 tso off gso off` at boot. It is a
systemd unit and not a `.link` file, because a `.link` file that matches `eno1` replaces
`99-default.link` and its naming rules. To check it, run `ethtool -k eno1` and look for
`tcp-segmentation-offload: off`.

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
`https://ha.dcunha.io/manifest.json`. The cluster Home Assistant is removed. Its volumes are kept
(§ Restore from the kept volumes or backups).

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
  `/mnt/data/supervisor/homeassistant/esphome`. The `esphome` app in the cluster is removed.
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
  after each one. The cluster Matter server is removed.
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
  coordinator takes one client. The cluster copy is removed. Never run it together with the
  add-on. Before you bring it back, set `boot` to `manual` and stop the add-on.
- Frigate stays in the cluster. It publishes to the new broker with its own login.
- The names `hass.dcunha.io` and `home-assistant.dcunha.io` go to the VM. The IoT address
  `10.10.152.10` is a second address on `enp6s0`, next to `10.10.152.30`.
- Homebridge uses the new broker. Its MQTT block in `config.json` points at
  `mosquitto.external-endpoints.svc.cluster.local:1883`. The cluster Mosquitto is removed, and the
  LoadBalancer address `10.10.99.96` is free.
- The cluster ESPHome is removed. The add-on Device Builder on the VM is the dashboard. The three
  devices use the native API, not MQTT.
- The two IKEA ALPSTUGA sensors (Matter nodes 12 and 13) are on the new fabric only. They were
  unavailable before and after the cutover.

### Restore from the kept volumes or backups

The cluster Home Assistant, Zigbee2MQTT, Mosquitto, Matter server and ESPHome were removed on
2026-12-12 in commit `79b89aebb`. The live services run on the HAOS VM. Flux removed the workloads,
Services, routes and Secrets. It kept the volumes and the backups on purpose.

The seven kept volumes are all in the `home-automation` namespace. The old files are in the commit
before the removal: `git show 79b89aebb^:<path>`.

- `config-home-assistant-0` and `home-assistant-cache`
- `config-zigbee-0`
- `config-mosquitto-0`
- `config-matter-server-0`
- `config-esphome-0` and `esphome-buildcache`

Nothing deletes these volumes. Each protection is in place:

- The five `config-*` volumes belong to no Flux Kustomization and no Helm release. Their
  StatefulSets are gone. Nothing owns them.
- `home-assistant-cache` has the annotation `kustomize.toolkit.fluxcd.io/prune: disabled`.
- `esphome-buildcache` has the annotation `helm.sh/resource-policy: keep`.
- The StorageClass `miroir` has reclaim policy `Delete`. This acts only if someone deletes the volume.
  Deleting a volume needs a new explicit decision. [#3811](https://git.dcunha.io/Exikle/home-infra/issues/3811)
  tracks it.

The kopia backups are in `ClusterRepository/atlas`. The `Snapshot` objects are gone from the cluster.
Removing the `SnapshotSchedule` made kopiur delete the objects and keep the data (the Retain
cascade, `kopiur.md` § Retiring an app does not purge its backups). Nothing prunes these snapshots
now, because no policy owns them. Each lineage is named `<username>@home-automation:<path>`.

| App            | Volume                    | Kopia identity                                                   | Newest snapshot ID at removal      |
| -------------- | ------------------------- | ---------------------------------------------------------------- | ---------------------------------- |
| Home Assistant | `config-home-assistant-0` | `home-assistant@home-automation:/pvc/home-assistant`             | `750c3e256cd3f73077e42a97ce1b1f78` |
| Home Assistant | `home-assistant-cache`    | `home-assistant-cache@home-automation:/pvc/home-assistant-cache` | `479493627c5283c69c70f53efbba55d0` |
| Zigbee2MQTT    | `config-zigbee-0`         | `zigbee@home-automation:/pvc/zigbee`                             | `e4825914f184e9fbb97f89625fdf8fba` |
| Mosquitto      | `config-mosquitto-0`      | `mosquitto@home-automation:/pvc/mosquitto`                       | `a7fcfc1b05fef530ffd7fc96c3a0ba20` |
| Matter server  | `config-matter-server-0`  | `matter-server@home-automation:/pvc/matter-server`               | `cf7fa5fd90c8c09ad99eac3193275965` |
| ESPHome        | `config-esphome-0`        | `esphome@home-automation:/pvc/esphome`                           | `f9842203c43485c0e595a7243955d0dc` |
| ESPHome        | `esphome-buildcache`      | `esphome-buildcache@home-automation:/pvc/esphome-buildcache`     | `4a5436b37cbf6cc57f5e3af62fdfe488` |

The snapshot IDs are the newest ones that the cluster listed just before the removal. Older IDs in
the same lineage still exist. To list them, use a kopia client on the repository, because kopiur
shows no `Snapshot` objects for them.

The shared Postgres database `home-assistant` and its role `home-assistant` are also kept. They hold
the old recorder history. The 1Password items stay as they were.

Before you bring any app back, make sure that it does not clash with the VM:

1. Home Assistant: the VM holds `10.10.152.10`. The old pod needs another address, or the VM must
   release it first with `ha network update enp6s0 --ipv4-method static --ipv4-address
   10.10.152.30/24`. The old Home Assistant has none of the automations that moved. Do not turn on
   its HomeKit bridges while the VM advertises the same ones.
2. Zigbee2MQTT: the coordinator takes one client. Set the add-on to `boot: manual`, run
   `ha apps stop 45df7312_zigbee2mqtt`, and wait until it is stopped. Copy `database.db`,
   `state.json` and `coordinator_backup.json` from the add-on folder onto the volume first. The
   add-on has newer state than the volume.
3. Mosquitto: the cluster broker is not needed. Frigate and Homebridge use the broker on the VM.
4. Matter: the old fabric is removed from each device. A volume restore does not put it back. To use
   a Matter server in the cluster again, open a commissioning window on each device from the new Home
   Assistant, and add the device with a new code.
5. Addresses: `10.10.152.11`, `10.10.152.13` and `10.10.99.96` are free. Make sure that nothing took
   them before you reuse them.

#### Bring a kept volume back into use

Use this when the volume holds the data that you want. The data does not need a restore.

1. Work in a T3 worktree thread on a `fix/<slug>` branch (`AGENTS.md` rule 7).
2. Copy the folder of the app from the commit before the removal:
   `git checkout 79b89aebb^ -- kube/clusters/artemis/apps/home-automation/<app>`. For Zigbee2MQTT,
   this also restores the `zigbee-watchdog` Kustomization, which lives in the same folder.
3. Add `- ./<app>/ks.yaml` to `kube/clusters/artemis/apps/home-automation/kustomization.yaml`, in
   alphabetical position.
4. Set `replicas` to `1` in the HelmRelease. The old files have `replicas: 0`.
5. Test it with `mise run //kube/clusters/artemis:test-ks home-automation <app>`. For Zigbee2MQTT,
   name both `zigbee` and `zigbee-watchdog`.
6. Make sure that the pod binds the old volume. Run
   `kubectl get pvc -n home-automation config-<app>-0 -o jsonpath='{.metadata.creationTimestamp}'`.
   The time must be before 2026-12-12. A StatefulSet binds a claim that already exists under the
   same name. It does not make a new one.
7. Commit and run `mise run --yes //:land fix/<slug> artemis:home-automation/<app>`.

The new `Restore` object for a bound claim completes as `TargetAlreadyBound` and writes nothing
(`kopiur.md` § Backing up an app). The new `SnapshotPolicy` has the same name, so it has the same kopia
identity. New snapshots continue the old lineage.

`home-assistant-cache` and `esphome-buildcache` are not StatefulSet claims. The old manifests name
them, so the new Kustomization finds them by name. `esphome-buildcache` still has the Helm
annotations for the release `esphome` in `home-automation`. Keep that release name.

#### Restore from an orphaned kopia lineage

Use this when the volume is gone or holds bad data. The `Snapshot` objects are gone, so a
`snapshotRef` has nothing to point at. Use the raw identity from the table above.

1. These lineages exist only in `ClusterRepository/atlas`. They were not kept in the Garage copy.
   `atlas` is suspended, so ask the user before you unsuspend it for the restore. The namespace no
   longer holds a repository secret, so set `credentialProjection.enabled: true` on the `Restore`
   (`kopiur-restore` skill § Credentials). `atlas` must also allow projection
   (`credentialProjection.allowed: true`), which it does not today.
2. Create a worktree, then follow `.agents/skills/kopiur-restore/SKILL.md` § Extract-only recovery.
   It restores into a new claim and never touches a live volume. Use this `Restore` where that
   skill shows `snapshotRef`:

```yaml
---
apiVersion: kopiur.home-operations.com/v1alpha1
kind: Restore
metadata:
    name: <app>-recovery
spec:
    credentialProjection:
        enabled: true
    repository:
        kind: ClusterRepository
        name: atlas
    source:
        identity:
            username: <username from the table>
            hostname: home-automation
            sourcePath: <path from the table>
            snapshotID: <snapshot ID from the table>
    target:
        pvcRef:
            name: <app>-recovery
    mover:
        securityContext:
            runAsUser: 1000
            runAsGroup: 1000
        podSecurityContext:
            fsGroup: 1000
    policy:
        onMissingSnapshot: Fail
```

3. Use `pvcRef`, never `pvc`. An owned claim is garbage-collected when the `Restore` completes.
4. The backups of `home-assistant-cache` ran as uid 0. Set `runAsUser` and `runAsGroup` to `0` for
   that lineage. Every other lineage used uid 1000.
5. To pick an older snapshot, replace `snapshotID` with `asOf` (an RFC 3339 time) or `offset`. The
   identity matches every snapshot of that lineage. Give `sourcePath` so the match stays exact.
6. Copy out the files that you need, or point the app at the new claim. Do not delete the `Restore`
   or the recovered claim until the user confirms the data is right.

The purge of these lineages is a separate decision, tracked in
[#3811](https://git.dcunha.io/Exikle/home-infra/issues/3811). Do not delete a `Snapshot` object or the
repository data before then.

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

### Rollback window

Forgejo moved here from container 105 on pantheon on 2026-12-11.
Keep container 105 stopped with `link_down=1` and keep the SQLite copies through the rollback window.
The SQLite copies are in `/var/lib/forgejo-source-reference/` and `/var/lib/forgejo/data/forgejo.db`.
Before any rollback, preserve new writes. The old copies do not contain writes to PostgreSQL.
The [migration scripts](../../scripts/hestia/forgejo-migration/) are reference tools, not host configuration.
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
