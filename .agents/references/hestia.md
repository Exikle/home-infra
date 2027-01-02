# Hestia

Hestia is a standalone NixOS host on the former Artemis node `ymir`. It runs Incus and the Home
Assistant OS (HAOS) virtual machine. The NixOS flake lives in `nix/`. Comin pulls and applies system
updates from Git. See [#3772](https://git.dcunha.io/exikle/home-infra/issues/3772) for open work.

For a fresh install, keep CSM on for video output and boot the USB stick from its UEFI entry.
Use `nixos-anywhere` to install. Follow the [install steps](../../nix/README.md#boot-the-usb-installer).

## Comin access

Comin fetches from Forgejo on Hestia at `ssh://git@10.10.99.24/Exikle/home-infra.git`.
Do not use `git.dcunha.io` here. A public record for `edge.dcunha.io` once sent that name to
Frostlink, where SSH timed out. The record is gone, but the fixed address does not depend on DNS. See
the LAN-side AAAA leak in [Networking § VLANs](networking.md#vlans).

Set `auth.username = "git"`. Comin defaults to `comin` even if the URL says `git@`.
The private key at `/var/lib/comin/deploy-key` never leaves hestia. To rotate it, generate a new
key on hestia and replace the read-only deploy key in Forgejo with the new public key. See the
[deploy-key steps](../../nix/README.md#enable-updates-from-forgejo).

## Kernel

`boot.kernelPackages` in `nix/hosts/hestia/configuration.nix` pins one longterm kernel series. Do not
use `linuxPackages_latest`: it moves to a new series as soon as nixpkgs does, before that series has
fixes. Do not pin a series that is not longterm: nixpkgs removes it soon after its last release, and
then every comin update fails to build. See the end dates on
[kernel.org](https://www.kernel.org/category/releases.html). Nixpkgs can also drop a longterm series
before a NixOS release that would outlive it, so move to the next one before that release.

Hestia has no remote console or power control. To try a new series, boot it once and keep the old
one as the default. Someone must be able to power cycle hestia by hand. Do not merge or push a change
to `nix/` on `main`, or push to `testing-hestia`, until the test ends: a comin deploy deletes the
`kernel-test` profile. Do not use `comin suspend` for this, because comin restores only part of that
state after a reboot.

"Check the default" below means: `sudo bootctl list` marks the right entry `(default)`, and no
`LoaderEntryDefault-*` or `LoaderEntryPreferred-*` is in `/sys/firmware/efi/efivars`. Those EFI
variables override `loader.conf`, and the `d` and `D` keys in the boot menu set them. Clear them with
`sudo bootctl set-preferred ""` and `sudo bootctl set-default ""` (`--help` does not list
`set-preferred`). If the default is still wrong, do not reboot.

1. Build the new system on hestia. Wait for comin to finish, because stopping it during a deployment
   kills the deployment and can leave services down. In `sudo comin status`, the Builder must show
   the newest `main` commit as `Built`, and the Deployer must show `Deployment succeeded` with the
   same `Outpath` as the Builder and an `Operation` that is not `test`. An older commit ID in the
   Deployer is fine, because comin skips a commit that builds the same system. In
   `sudo comin status --json`, `is_deploying` must be `false` and `generation_to_deploy` must be
   `null`: only the JSON shows a queued deployment. Then run `sudo systemctl stop comin`, so that it
   cannot deploy before the reboot. It starts again at boot. Set the new system as its own profile with
   `sudo nix-env -p /nix/var/nix/profiles/system-profiles/kernel-test --set <new system>`.
2. Run `sudo /nix/var/nix/profiles/system-profiles/comin/bin/switch-to-configuration boot`. This
   writes a boot entry for each profile and makes the last system that comin deployed the default.
   Check the default: it must be the old kernel's entry. Find the new entry in the same list.
3. Shut down the VM (§ Home Assistant OS) and wait for `STOPPED`.
4. Check that the new entry still exists in `/boot/loader/entries`. Then run
   `sudo bootctl set-oneshot <new entry>.conf` and reboot at once. If you cancel the reboot, run
   `sudo bootctl set-oneshot ""`, `sudo incus start haos` and `sudo systemctl start comin`. If the
   entry is missing, start the VM again and go back to step 1.
5. After the boot, check that `uname -r` shows the new kernel, that no `LoaderEntryOneShot-*` is left
   in `/sys/firmware/efi/efivars`, and that comin is active. Check the default: it must still be the
   old entry. The next reboot or power cycle then goes back to the old kernel.

If the network does not come up, power cycle hestia by hand.

If the test passes, merge the change while the new kernel runs. Wait until `sudo comin status` shows
`Deployment succeeded` for that commit, with the same `Outpath` as `readlink /run/booted-system`. If
the `Outpath` differs, do not reboot: make the old system the default with the command to go back.
Comin makes it the default, so no second reboot is needed. If the test fails, check that the default
is the old entry, shut down the VM as in step 3, then reboot.

In both cases, then run `sudo rm /nix/var/nix/profiles/system-profiles/kernel-test*` and the command
in step 2 to remove the test entry. Check the default: it must be the new kernel's entry after a pass,
and the old one after a fail.

To go back after the merge, run `sudo <old system>/bin/switch-to-configuration boot` and check that
the default is the old entry. Shut down the VM as in step 3, reboot, and revert the change. If hestia
is not reachable, power cycle it, pick the old entry in the boot menu (it shows for 5 seconds) and
press Enter. Then do the steps above. Do not press `d` or `D`, or use `bootctl set-default <entry>`:
later comin deploys would not become the default.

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
`kube/apps/external-endpoints/services/artemis/home-assistant/inputs.yaml`. The other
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

- Mosquitto runs as the HAOS add-on `core_mosquitto`, port 1883 only. It has two logins:
  `zigbee2mqtt` and `homebridge`. Each login is two fields,
  `MQTT_<NAME>_USERNAME` and `MQTT_<NAME>_PASSWORD`, in the 1Password item `home-assistant` in the
  `artemis` vault. Home Assistant uses its own add-on login through Supervisor discovery. The
  add-on refuses anonymous clients.
- Artemis reaches the broker at `mosquitto.external-endpoints.svc.cluster.local:1883`. This is a
  headless Service and an EndpointSlice for `10.10.99.25:1883`, in
  `kube/apps/external-endpoints/services/artemis/mosquitto/`. Its Gatus name is
  `mosquitto-hestia`, because Gatus rejects two endpoints with the same name and group.
- Zigbee2MQTT runs as the add-on `45df7312_zigbee2mqtt` (repository
  `https://github.com/zigbee2mqtt/hassio-zigbee2mqtt`), with its data in
  `/mnt/data/supervisor/homeassistant/zigbee2mqtt`. It uses the same network as before: IEEE
  `0x00124b002f8e4bd7`, PAN `0x5be9`, extended PAN `0cb4849cabb75d2c`, channel 11, through the
  coordinator at `tcp://10.10.152.90:6638`. The add-on has `boot: auto` and its watchdog on. The
  coordinator takes one client. The cluster copy is removed. Never run it together with the
  add-on. Before you bring it back, set `boot` to `manual` and stop the add-on.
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

The six kept volumes are all in the `home-automation` namespace. The old files are in the commit
before the removal: `git show 79b89aebb^:<path>`.

- `config-home-assistant-0`
- `config-zigbee-0`
- `config-mosquitto-0`
- `config-matter-server-0`
- `config-esphome-0` and `esphome-buildcache`

`home-assistant-cache` was deleted on 2026-12-30 with the user's approval. It was mounted at
`/config/.venv` and had no backup. If you bring the old Home Assistant back, its `pvc.yaml` makes a
new, empty volume.

Nothing deletes the kept volumes. Each protection is in place:

- The five `config-*` volumes belong to no Flux Kustomization and no Helm release. Their
  StatefulSets are gone. Nothing owns them.
- `esphome-buildcache` has the annotation `helm.sh/resource-policy: keep`.
- The StorageClass `miroir` has reclaim policy `Delete`. This acts only if someone deletes the volume.
  Deleting a volume needs a new explicit decision. [#3811](https://git.dcunha.io/Exikle/home-infra/issues/3811)
  tracks it.

The kopia backups of these volumes were only in `ClusterRepository/atlas`, which was deleted with
its data on 2026-12-24 (#4006). The kept volumes are now the only copy. The table records what the
lineages were.

| App            | Volume                    | Kopia identity                                               | Newest snapshot ID at removal      |
| -------------- | ------------------------- | ------------------------------------------------------------ | ---------------------------------- |
| Home Assistant | `config-home-assistant-0` | `home-assistant@home-automation:/pvc/home-assistant`         | `750c3e256cd3f73077e42a97ce1b1f78` |
| Zigbee2MQTT    | `config-zigbee-0`         | `zigbee@home-automation:/pvc/zigbee`                         | `e4825914f184e9fbb97f89625fdf8fba` |
| Mosquitto      | `config-mosquitto-0`      | `mosquitto@home-automation:/pvc/mosquitto`                   | `a7fcfc1b05fef530ffd7fc96c3a0ba20` |
| Matter server  | `config-matter-server-0`  | `matter-server@home-automation:/pvc/matter-server`           | `cf7fa5fd90c8c09ad99eac3193275965` |
| ESPHome        | `config-esphome-0`        | `esphome@home-automation:/pvc/esphome`                       | `f9842203c43485c0e595a7243955d0dc` |
| ESPHome        | `esphome-buildcache`      | `esphome-buildcache@home-automation:/pvc/esphome-buildcache` | `4a5436b37cbf6cc57f5e3af62fdfe488` |

The snapshot IDs are the newest ones that the cluster listed just before the removal.

The shared Postgres database `home-assistant` and its role `home-assistant` are also kept. They hold
the old recorder history. The 1Password items `zigbee`, `esphome`, `leviton`, `govee` and
`pirate-weather` are in the vault `hestia`, which no cluster can read. `home-assistant` stays in
`artemis`, because `mcp-ha` reads it. To bring an app back to the cluster, copy its item to `artemis`
first.

Before you bring any app back, make sure that it does not clash with the VM:

1. Home Assistant: the VM holds `10.10.152.10`. The old pod needs another address, or the VM must
   release it first with `ha network update enp6s0 --ipv4-method static --ipv4-address
   10.10.152.30/24`. The old Home Assistant has none of the automations that moved. Do not turn on
   its HomeKit bridges while the VM advertises the same ones.
2. Zigbee2MQTT: the coordinator takes one client. Set the add-on to `boot: manual`, run
   `ha apps stop 45df7312_zigbee2mqtt`, and wait until it is stopped. Copy `database.db`,
   `state.json` and `coordinator_backup.json` from the add-on folder onto the volume first. The
   add-on has newer state than the volume.
3. Mosquitto: the cluster broker is not needed. Homebridge uses the broker on the VM.
4. Matter: the old fabric is removed from each device. A volume restore does not put it back. To use
   a Matter server in the cluster again, open a commissioning window on each device from the new Home
   Assistant, and add the device with a new code.
5. Addresses: `10.10.152.11`, `10.10.152.13` and `10.10.99.96` are free. Make sure that nothing took
   them before you reuse them.

#### Bring a kept volume back into use

Use this when the volume holds the data that you want. The data does not need a restore.

1. Work in a T3 worktree thread on a `fix/<slug>` branch (`AGENTS.md` rule 7).
2. Copy the folder of the app from the commit before the removal:
   `git checkout 79b89aebb^ -- kube/clusters/artemis/apps/home-automation/<app>`. That commit has the
   old layout. Move the folder to `kube/apps/home-automation/<app>/` and put its parts in `artemis/`.
   Then change each `path`, `sourceRef`, `components` and `postBuild` entry in `ks.yaml` to the shape in
   `app-structure.md`. `kube-menus` names each variable that nothing uses any more. For Zigbee2MQTT, this also restores the `zigbee-watchdog` Kustomization, which
   lives in the same folder.
3. Add `- ../../../../apps/home-automation/<app>/ks.yaml` to `kube/clusters/artemis/apps/home-automation/kustomization.yaml`, in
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

`esphome-buildcache` is not a StatefulSet claim. The old manifests name it, so the new Kustomization
finds it by name. It still has the Helm annotations for the release `esphome` in `home-automation`.
Keep that release name.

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
The [GitHub theme](https://github.com/whereareiam/forgejo-github-theme) is pinned in
`homelab.forgejo.githubTheme`.
When you update Forgejo, make sure that the theme supports its major version.
Each of the three archives has its own version and hash, so that Renovate can update them. Keep the
three versions the same.

### PostgreSQL backups

The nightly `pg_dump` of every database (`services.postgresqlBackup`) stays on hestia in
`/var/backup/postgresql`. barman-cloud sends the off-box copy to Garage on atlas, in bucket
`hestia-barman` with server name `pg19` (`homelab.postgresql.barman` in
`nix/modules/services/postgresql.nix`):

- `archive_command` ships each WAL segment with `barman-cloud-wal-archive --gzip`.
  `archive_timeout` is 5 minutes. Do not switch to `--zstd`: the nixpkgs `barman` package lacks
  the `zstandard` Python module, and every archive would fail.
- `postgresql-barman-backup.timer` takes a base backup at 00:30 and then deletes backups outside
  a 14-day recovery window, like the clusters.

Make the bucket and key before this lands, or failed archiving keeps WAL on the root disk. Follow
`terraform.md` § Garage on atlas: one bucket `hestia-barman` and one key `hestia-barman`, read
and write on that bucket only (made 2026-12-24). The key is in the 1Password item `barman-hestia`
(vault `hestia`), fields `GARAGE_ACCESS_KEY_ID` and `GARAGE_SECRET_ACCESS_KEY`. Hestia
does not read 1Password, so the key is copied by hand to `/var/lib/postgresql-secrets/barman.env`, owner root, mode `0600`:

```sh
AWS_ACCESS_KEY_ID=<GARAGE_ACCESS_KEY_ID>
AWS_SECRET_ACCESS_KEY=<GARAGE_SECRET_ACCESS_KEY>
AWS_DEFAULT_REGION=garage
```

Then restart `postgresql.service`, so the archiver reads the file. To check it:

- `sudo -u postgres psql -c 'SELECT archived_count, failed_count, last_failed_wal FROM pg_stat_archiver'`.
  `failed_count` must not grow.
- `sudo systemctl start postgresql-barman-backup.service`, then list the backups with
  `barman-cloud-backup-list --cloud-provider aws-s3 --endpoint-url https://garage.dcunha.io --addressing-style path s3://hestia-barman/ pg19`
  (the same env vars set). The newest one must show `DONE`.

Still open in [#3799](https://git.dcunha.io/Exikle/home-infra/issues/3799): a restore test into a
scratch instance, an off-site copy (Garage keeps one copy), and the `pg_upgrade` path for 19 to 20.

### Alerts

Hestia sends its own Pushover message when a service in `homelab.pushover.failureServices` fails
(`nix/modules/services/pushover.nix`), at most one an hour for each service. It uses the token in the
1Password item `pushover` (vault `hestia`). Copy the keys by hand to `/var/lib/pushover/token`
(`PUSHOVER_TOKEN`) and `/var/lib/pushover/user` (`PUSHOVER_USER_KEY`), owner root, mode `0600`, with
no trailing newline. The hourly limit resets when hestia reboots. A send is retried, so a slow reply
from Pushover can give a second copy.

Hestia cannot report its own outage. Artemis covers that with a ping. `HestiaMetricsMissing` fires when
hestia answers the ping but its node-exporter metrics stop. Most other hestia alerts need those metrics.

Artemis also alerts on disk health, btrfs errors, late or missing backups, failed updates, and a
service or timer that stays failed for 5 minutes. That last one is a fallback for a lasting failure.
It does not see a service that recovers or restarts sooner. Those messages use the Artemis token.

`HestiaWalArchivingStalled` fires when a WAL file has waited more than about 35 minutes to be archived.
It stays quiet when PostgreSQL is idle, because nothing waits. `HestiaWalArchiveFailing` fires when
archiving fails repeatedly over about 15 minutes or more, even if some files get through.
`HestiaPostgresMetricsMissing` fires when the waiting-file check has no data.

### Metrics

`vmagent` on hestia reads node-exporter (`:9100`), postgres-exporter (`:9187`), smartctl-exporter
(`:9633`) and comin (`:4243`) every 30 seconds. It sends them to VictoriaMetrics on Artemis through
`https://vmsingle.dcunha.io`, as `instance="hestia"` and `cluster="hestia"`. The firewall keeps those
ports closed to other machines.

Metrics that hestia collected before it had its own label carry `cluster="artemis"`. Do not change the
label before you read `observability.md` § One cluster per reader: the Artemis alerts must read the new
value first. To undo, use two PRs. Change the label back, wait until new data arrives with
`cluster="artemis"`, then change the filter.

When Artemis is down, vmagent keeps about 1 GB of unsent metrics in `/var/cache/vmagent` and sends them
later. When that is full, it drops the oldest first. The folder can grow a little larger, because
vmagent deletes sent data in chunks.

postgres-exporter listens only on localhost. It logs in through the local socket as the role
`postgres-exporter`, which has no password and only `pg_monitor`. `postgresql-exporter-role.service`
makes that role.

Do not also scrape hestia from Artemis. The two copies get different labels, so sums count twice.

### Logs

`systemd-journal-upload` sends the journal to VictoriaLogs on Artemis through `https://logs.dcunha.io`.
In VictoriaLogs, search for `{cluster="hestia"}`. Logs that hestia sent before it had its own label have no
`cluster` field. `{_HOSTNAME="hestia"}` finds both. Add `SYSLOG_IDENTIFIER` to pick a service, for
example `{cluster="hestia",SYSLOG_IDENTIFIER="forgejo"}`.

It saves its position in the journal, so logs from a VictoriaLogs outage are sent later. An
interrupted upload can store some lines twice. The first start begins at the newest line and does not
send older logs. Hestia keeps them until its journal rotates.

If the saved position is lost later, the uploader refuses to start, so that it does not skip logs
silently. To start again at the newest line, stop `systemd-journal-upload`, delete `state` and
`initialized` in `/var/lib/systemd/journal-upload/`, and start it. This skips the unsent logs. Do the
same if the position is damaged, or if the uploader was off for a long time.

`HestiaLogsNotShipping` fires after about 45 minutes with no successful upload while hestia is up. It
counts all journald uploads, so change it before a second machine sends its journal. It does not see
a single line of 256 KB or more, because VictoriaLogs drops that text and still accepts the upload.

Anyone on the LAN can read these logs without a login. They include `sudo` command lines, SSH logins
and short-lived OAuth codes from Forgejo. The user accepted this on 2026-12-31.

### Operations

On Hestia, use `sudo systemctl restart forgejo.service` to restart Forgejo.
Read `sudo journalctl -u forgejo.service -u sshd-git.service -u postgresql.service` for service logs.
Use `sudo comin status` to see the built and deployed commits and store paths.
Use `sudo journalctl -u comin.service` for update logs.

### Rollback window (closed)

Forgejo moved here from container 105 on pantheon on 2026-12-11. The rollback window closed on 2026-12-24.
Container 105 was destroyed on pantheon, with its snapshot timer and the `forgejo-daily` vzdump job.
Its last vzdump archives stay in `bulkpool-backups` until pruned by hand.
The SQLite copies, the `lost_and_found-*.sql.zst` exports and the rehearsal database files were deleted from Hestia.
PostgreSQL is now the only copy, backed up as described in § PostgreSQL backups.
The [migration scripts](../../scripts/hestia/forgejo-migration/) are reference tools, not host configuration.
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

Land `nix/` changes on `main` by PR or direct push, as
[Commit Style](../instructions/commit-style.md#pr-or-direct-push) describes. `land` does not cover
them. Test them as above before you merge or push. Comin pulls and deploys from `main`.
