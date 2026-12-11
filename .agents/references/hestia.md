# Hestia

Hestia is a standalone NixOS host on the former Artemis node `ymir`. It runs Incus and the Home
Assistant OS (HAOS) virtual machine. The NixOS flake lives in `nix/`. Comin pulls and applies system
updates from Git. See [#3772](https://git.dcunha.io/exikle/home-infra/issues/3772) for open work.

For a fresh install, keep CSM on for video output and boot the USB stick from its UEFI entry.
Use `nixos-anywhere` to install. Follow the [install steps](../../nix/README.md#boot-the-usb-installer).

## Comin access

Comin fetches from the Forgejo container at `ssh://git@10.10.99.24/Exikle/home-infra.git`.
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

The gateway verifies the connection to hestia with the self-signed certificate in ConfigMap
`incus-ca-cert`. If Incus regenerates `server.crt`, replace the certificate in that ConfigMap.

The UI uses Zitadel OIDC for sign-in. Only members of `app-admin` can sign in through the `incus`
client. Everyone who signs in gets full Incus access. You can still connect directly with a client
certificate at `10.10.99.204:8443`.

## Home Assistant OS

The VM is `haos`. To import its disk and create the VM, follow [HAOS VM](../../nix/README.md#haos-vm).

- `eth0` (`enp5s0` in HAOS) uses `br-lab` with MAC `02:48:41:4f:53:01`. It gets its LAB IPv4
  address and default route from DHCP. IPv6 is off on this card.
- `eth1` (`enp6s0` in HAOS) uses `br-iot` with MAC `02:48:41:4f:53:02`. Its address is
  `10.10.152.30/24`, with no IPv4 gateway. The cluster pod owns `10.10.152.10`. IPv6 is automatic:
  the UCG supplies the IPv6 default route in its router advertisements.

## Forgejo

This procedure moves Forgejo from container 105 on pantheon to hestia. It keeps the address, URLs,
`git` user, and SSH host keys. Do not run these steps during preparation.

### Before the outage

1. Make sure that hestia runs the same Forgejo version as container 105 or a newer version.
2. Make sure that hestia mounts `/var/lib/forgejo/data/packages` from atlas with owner `103:112`.
3. Keep SQLite at `/var/lib/forgejo/data/forgejo.db`. Do not convert it to PostgreSQL during the move.
4. Keep the existing `SECRET_KEY`. Container 105 uses the built-in default. Never generate a replacement.
   Compare the seeded file with the key in the rendered configuration without printing either value.
5. Prepare a separate OpenSSH service that accepts only `git` on `10.10.99.24:22`.
   Use the old host keys from `/var/lib/forgejo-hostkeys`. Disable passwords, forwarding, and interactive sessions.
   Use the generated `/var/lib/forgejo/.ssh/authorized_keys` file. Accept `GIT_PROTOCOL`.
6. Prepare the admin SSH change with `services.openssh.listenAddresses` set to `10.10.99.204:22` only.
   Keep the admin host keys. Test admin access before you start the Git listener.
7. Build the cutover generation before the outage. Prepare a way to activate it locally on hestia.
   Comin cannot fetch from `.24` while both Forgejo instances are offline.
   Compare the rendered configuration with the source reference. Carry over login, registration, and signing settings.
   Set the instance signing key path to the copied key under `/var/lib/forgejo/.ssh`.
8. The lead notifies all active Paseo sessions before and after the move. Ask them to re-push after service resumes.
9. Pause Forgejo runners and Renovate. Wait for running jobs and Git writes to finish.

### Move the service

1. Stop Forgejo on container 105. Keep container 105 reachable for the final copy.
2. Copy the final data with `rsync -aHAX --numeric-ids`. Copy packages to the mounted atlas share.
   Skip old backups, the archive cache, the rendered configuration, and the seed files.
   Copy the Git user's `.ssh` and refresh the staged host keys. Keep the LXC configuration as a reference only.
3. Take a final SQLite backup with `sqlite3 .backup` after the source stops. Do not copy a live WAL file.
   Run `PRAGMA quick_check` on the backup. Replace the staged database only if the result is `ok`.
4. Shut down container 105 on pantheon. Set `link_down=1` on `net0` and keep its other network values.
   Make sure that container 105 is stopped and cannot reclaim `.24` at boot.
5. Apply the prepared configuration on hestia. Put `10.10.99.24/24` on `br-lab` only after container 105 is isolated.
   Allow HTTP port `3000` from the gateway on LAB. Keep the admin SSH listener at `.204`.
6. Run the offline checks on the final copy. The first start regenerates repository hooks and SSH key commands.
   The copied key commands use LXC paths. Do not open Git SSH until hestia regenerates them.
7. Create `/var/lib/forgejo-cutover-approved` on hestia. Start `forgejo.service` on hestia.
8. Make sure that `http://10.10.99.24:3000/api/healthz` and `https://git.dcunha.io/api/healthz` return success.
9. Make sure that the regenerated SSH key commands point to the Nix binary and new configuration.
   Start the Git-only OpenSSH service. Compare the served host-key fingerprints with the staged public keys.
10. Test `git ls-remote` with strict host-key checking, over LAN and through `git.dcunha.io`.
    Test a push to a test repository. Check instance signing, OIDC login, and package downloads.
11. Run `comin fetch` on hestia. Make sure that it can fetch from `.24` as `git`.
    Comin and the external-endpoints Forgejo EndpointSlice keep `.24`. The SSH ListenerSet keeps port `22`.
    No route or URL changes are needed.
12. Resume the runners and Renovate after the checks pass. Notify the active Paseo sessions to re-push.

### Roll back

1. If hestia accepts writes, stop and preserve its data. Do not silently discard changes by booting the old copy.
   Reconcile any new writes before returning to container 105.
2. Stop Forgejo and the Git-only OpenSSH service on hestia. Remove the cutover marker.
3. Remove `.24` from hestia and its boot configuration. Make sure that hestia no longer owns the address.
4. Clear `link_down` on container 105. Start the container and Forgejo on pantheon.
5. Repeat the health, host-key, Git, and comin checks. Resume the runners and Renovate only after those checks pass.
6. Keep the Ansible role and container 105 as the rollback path until two weeks after cutover.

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
