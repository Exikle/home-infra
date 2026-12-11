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

### Prepare the activation and copy

On hestia, find the built configuration with `sudo readlink -f /var/lib/forgejo-source-reference/cutover-system`.
The link keeps the build in the Nix store. Do not activate it before the outage.
The patch is `/tmp/opencode/hestia-forgejo-cutover.patch` on Arcana. Keep it off `main` until hestia serves Forgejo.
If `main` changes under `nix/`, rebuild the patch against the new revision and replace the store link before cutover.
The offline check script is on hestia at `/var/lib/forgejo-source-reference/cutover-rehearsal.sh`.

From Arcana, make sure that this command prints `forgejo`. `-S none` opens a fresh SSH connection.
`-A` forwards the SSH agent. `sudo` preserves its socket so root on hestia can use it.

```sh
ssh -A -S none -o BatchMode=yes -o StrictHostKeyChecking=yes exikle@10.10.99.204 \
  'sudo -n --preserve-env=SSH_AUTH_SOCK ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/etc/ssh/ssh_known_hosts root@10.10.99.24 hostname'
```

### Move the service

From Arcana, stop Forgejo on container 105. Keep the container reachable for the copy.

```sh
ssh root@10.10.99.24 'systemctl stop forgejo.service && test "$(systemctl show forgejo.service -p ActiveState --value)" = inactive'
```

From Arcana, use the same SSH transport for the final copy. Stop if any command fails.
This leaves the seed files, managed styles, and generated configuration on hestia intact.
The SQLite backup API copies committed data into a separate file without copying the WAL.

```bash
ssh -A -S none -o BatchMode=yes -o StrictHostKeyChecking=yes exikle@10.10.99.204 \
  'sudo -n --preserve-env=SSH_AUTH_SOCK bash -se' <<'BASH'
set -euo pipefail
umask 077
for unit in forgejo forgejo-secrets sshd-git; do
  test "$(systemctl show "$unit" -p ActiveState --value)" = inactive
done
test ! -e /var/lib/forgejo-cutover-approved
state=/var/lib/forgejo
reference=/var/lib/forgejo-source-reference
packages=$state/data/packages
stat "$packages/." >/dev/null
test "$(findmnt -n -t nfs,nfs4 -M "$packages" -o SOURCE)" = 10.10.99.100:/mnt/atlas/forgejo-packages
src=root@10.10.99.24
transport=(ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/etc/ssh/ssh_known_hosts)
rs=(rsync -aHAX --numeric-ids -e "${transport[*]}")
"${transport[@]}" "$src" 'test "$(systemctl show forgejo.service -p ActiveState --value)" = inactive'
"${rs[@]}" --delete --exclude=/backups --exclude=/data/repo-archive \
  --exclude=/data/forgejo.db --exclude='/data/forgejo.db-*' --exclude=/data/packages \
  --exclude=/custom/conf --exclude=/.ssh \
  --exclude='/custom/public/assets/css/theme-anthracite*.css' \
  --exclude='/custom/public/assets/css/theme-solarized*.css' \
  "$src:/var/lib/forgejo/" "$state/"
"${rs[@]}" --delete "$src:/var/lib/forgejo/data/packages/" "$packages/"
"${rs[@]}" --delete "$src:/home/git/.ssh/" "$state/.ssh/"
"${rs[@]}" --chown=root:root --chmod=F600 "$src:/etc/forgejo/app.ini" "$reference/app.ini"
"${rs[@]}" "$src:/etc/ssh/ssh_host_*" /var/lib/forgejo-hostkeys/
snapshot=$(mktemp "$state/data/.forgejo.db.XXXXXXXX")
trap 'rm -f -- "$snapshot"' EXIT
"${transport[@]}" "$src" 'python3 -c '\''import sqlite3,sys; src=sqlite3.connect("file:/var/lib/forgejo/data/forgejo.db?mode=ro",uri=True,timeout=30); dst=sqlite3.connect(":memory:"); src.backup(dst); sys.stdout.buffer.write(dst.serialize())'\''' > "$snapshot"
nix shell --offline nixpkgs#python3 -c python3 - "$snapshot" <<'PY'
import sqlite3, sys
with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as db:
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise SystemExit("SQLite quick_check failed")
PY
chown 103:112 "$snapshot"
chmod 0600 "$snapshot"
rm -f -- "$state/data/forgejo.db-wal" "$state/data/forgejo.db-shm"
mv -T "$snapshot" "$state/data/forgejo.db"
BASH
```

On hestia, run the offline check on the final copy. Read the output before you continue.
The copied `authorized_keys` paths are the only expected error.

```sh
sudo bash /var/lib/forgejo-source-reference/cutover-rehearsal.sh \
  /var/lib/forgejo-source-reference/cutover-system
```

On pantheon, shut down container 105. Disable boot and disconnect `net0` without changing its other values.
Do not proceed until `pct status 105` reports `stopped` and `pct config 105` shows `link_down=1`.

```bash
set -euo pipefail
pct shutdown 105 --timeout 60
test "$(pct status 105)" = 'status: stopped'
net0=$(pct config 105 | sed -n 's/^net0: //p')
test -n "$net0"
pct set 105 --onboot 0 --net0 "${net0},link_down=1"
pct config 105 | grep -E '^net0: .*link_down=1([, ]|$)'
```

On hestia, keep a console or a second admin session open. Stop comin until you push the cutover commit.
Keep the previous build for rollback. Switch to the prepared build before you create the marker.

```bash
set -euo pipefail
cutover=$(sudo readlink -f /var/lib/forgejo-source-reference/cutover-system)
test -x "$cutover/bin/switch-to-configuration"
sudo systemctl stop comin.service
sudo nix-store --realise --add-root /var/lib/forgejo-source-reference/pre-cutover-system "$(readlink -f /run/current-system)"
sudo nix-env --profile /nix/var/nix/profiles/system --set "$cutover"
sudo systemd-run --wait --unit=hestia-forgejo-switch "$cutover/bin/switch-to-configuration" switch
ip -br -4 address show br-lab
ss -ltn
```

From Arcana, make sure that a fresh admin connection to `.204` works.
On hestia, make sure that `br-lab` holds both addresses and only admin SSH listens on port `22`.
Then start Forgejo. Wait for the local and public health checks before you start Git SSH.

```sh
sudo install -m 0600 /dev/null /var/lib/forgejo-cutover-approved
sudo systemctl start forgejo.service
curl --fail --retry 12 --retry-connrefused --retry-delay 2 --max-time 5 http://10.10.99.24:3000/api/healthz
curl --fail --retry 12 --retry-delay 2 --max-time 5 https://git.dcunha.io/api/healthz
```

On hestia, make sure that every key uses the new Forgejo command. The first start regenerates the commands.

```bash
set -euo pipefail
forgejo=$(systemctl cat forgejo.service | sed -n 's/^ExecStart=\([^ ]*\) web .*/\1/p')
test -n "$forgejo"
sudo awk -v cmd="command=\"$forgejo --config=/var/lib/forgejo/custom/conf/app.ini serv key-" '
  /^[[:space:]]*(#|$)/ { next }
  { count++; if (index($0, cmd) != 1) bad++ }
  END { exit (count == 0 || bad != 0) }
' /var/lib/forgejo/.ssh/authorized_keys
sudo systemctl start sshd-git.service
ss -ltn
sudo ssh-keygen -lf /var/lib/forgejo-hostkeys/ssh_host_ed25519_key.pub
ssh-keyscan -T 5 -t ed25519 10.10.99.24 2>/dev/null | ssh-keygen -lf -
```

Make sure that both fingerprints match. From Arcana, test both SSH paths with the existing known host keys.

```sh
GIT_SSH_COMMAND='ssh -o StrictHostKeyChecking=yes' git ls-remote ssh://git@10.10.99.24/Exikle/home-infra.git HEAD
GIT_SSH_COMMAND='ssh -o StrictHostKeyChecking=yes' git ls-remote ssh://git@git.dcunha.io/Exikle/home-infra.git HEAD
```

Test a push to a test repository. Make sure that instance signing, OIDC login, and package downloads work.
Commit the cutover patch with a good signature. Push it to `main` by fast-forward only.
On hestia, run `sudo systemctl start comin.service`, `sudo comin fetch`, and `sudo comin status`.
Make sure that comin fetches from `.24` and reports the cutover commit with the prepared store path.
Resume the runners and Renovate. Notify the active Paseo sessions to re-push.

### Roll back

1. If hestia accepts writes, stop and preserve its data. Do not silently discard changes by booting the old copy.
   Reconcile any new writes before returning to container 105.
2. If you already pushed the cutover commit, revert it on `main` before you resume comin.
3. On hestia, restore the previous build. Keep comin stopped until the old service works again.

    ```bash
    set -euo pipefail
    sudo systemctl stop comin.service sshd-git.service forgejo.service forgejo-secrets.service
    sudo rm -f /var/lib/forgejo-cutover-approved
    previous=$(sudo readlink -f /var/lib/forgejo-source-reference/pre-cutover-system)
    test -x "$previous/bin/switch-to-configuration"
    sudo nix-env --profile /nix/var/nix/profiles/system --set "$previous"
    sudo systemd-run --wait --unit=hestia-forgejo-rollback "$previous/bin/switch-to-configuration" switch
    ip -br -4 address show br-lab
    ```

4. If hestia no longer holds `.24`, clear `link_down` on container 105. Restore its boot setting.

    ```bash
    set -euo pipefail
    net0=$(pct config 105 | sed -n 's/^net0: //p')
    [[ $net0 == *,link_down=1* ]]
    pct set 105 --onboot 1 --net0 "${net0/,link_down=1/}"
    pct start 105
    pct exec 105 -- systemctl start forgejo.service
    ```

5. Repeat the health, SSH host key, and Git checks against container 105. Start comin after the checks pass.
6. Resume the runners and Renovate after comin fetches from container 105.
7. Keep the Ansible role and container 105 as the rollback path until two weeks after cutover.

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
