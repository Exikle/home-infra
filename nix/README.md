# NixOS on hestia

This flake pins the inputs to the NixOS build for hestia. Hestia runs Forgejo on PostgreSQL and hosts the Home Assistant OS VM in Incus. See the [operations guide](../.agents/references/hestia.md). Comin pulls and applies system updates from Git.

## Layout

`modules/` holds settings that hosts can share. `hosts/` holds each host's settings, hardware, and disks.

To add a host, create a folder in `hosts/` and list its configuration in `flake.nix`.
Import `modules/common` for an installed host. To share a service, add a module in `modules/services/`.
Import it in each host that needs it. Set addresses and other host values in the host's configuration.

The Forgejo module installs the GitHub theme, its page templates, and its wording. See the [theme update notes](../.agents/references/hestia.md#forgejo-theme).

## Tasks

`nix/mise.toml` holds the tasks for this flake. They need Nix on the machine.

- `mise run //nix:check` runs `nix flake check`.
- `mise run //nix:build` builds the hestia system.
- `mise run //nix:iso` builds the USB installer. The image lands in `result/iso/` at the repo root.
- `mise run //nix:install <ip>` installs hestia. See [Install to the SATA disk](#install-to-the-sata-disk).
- `mise run //nix:update` updates `flake.lock`.

## Boot the USB installer

1. Write `hestia-installer.iso` to a USB stick as a disk image. This erases the stick.
2. Keep CSM on. Turning it off stops video output.
3. Boot hestia from the USB stick's UEFI entry.
4. Connect the cable to `eno1` (MAC `d8:5e:d3:00:ea:81`). Leave `enp3s0` unused.
5. Use the address shown by `ip -br address` on the live USB for `nixos-anywhere`. After installation, use `10.10.99.204` on `eno1.1099`.
6. Make sure that `/sys/firmware/efi` exists on the live USB before you install.

The installer accepts the configured SSH key for `root`. The installed system only accepts the key for `exikle` and does not allow root SSH login.

## Prepare the configuration

1. Run `ls -l /dev/disk/by-id/` and `lsblk -o NAME,SIZE,MODEL,TRAN` on the installer.
2. Match the 128 GB SATA M.2 disk to its whole-disk link in `/dev/disk/by-id/`.
3. Make sure that the whole-disk link matches `hosts/hestia/disk-config.nix`.
4. If the hardware changes, run `nixos-generate-config --show-hardware-config --no-filesystems` on the installer. Save its output as `hosts/hestia/hardware-configuration.nix` in the checkout. Disko supplies the file systems.

Systemd-boot uses a 1 GiB EFI system partition mounted at `/boot`.

## Install to the SATA disk

Do not run `nixos-anywhere` until the target IP and disk ID match hestia. Disko erases the disk named in `disk-config.nix`.

From the repo root on a machine with Nix and access to the installer's SSH key, run this command. Replace `<ip>` with the installer IP address. It asks before it starts.

```sh
mise run //nix:install <ip>
```

It runs `nix run github:nix-community/nixos-anywhere -- --flake 'path:./nix#hestia' --target-host root@<ip>`.

Remove the USB stick after installation. Boot from the SATA disk. Log in at `exikle@10.10.99.204` with your SSH key. The installed system uses VLAN 1099 on `eno1`. If SSH does not connect, use the local console to inspect the boot and network status. Run `sudo tailscale up` on hestia if you want to sign in to Tailscale.

## Enable updates from Forgejo

Make sure that `main` contains the final disk, hardware and boot configuration before you add the deploy key. A deploy key gives this host access to one repository.

1. On hestia, create `/var/lib/comin` as root with mode `0700`.
2. Generate a dedicated SSH key on hestia. Save it at `/var/lib/comin/deploy-key` with owner `root` and mode `0600`. Do not set a passphrase. Comin cannot prompt for it.
3. Add only the public key to `Exikle/home-infra` in Forgejo as a read-only deploy key.
4. Run `sudo systemctl restart comin` on hestia.
5. Run `sudo journalctl -u comin -b` on hestia. Make sure that comin can fetch `main` from Forgejo.

Keep the private key off Git and out of the installer image. Comin verifies the pinned Forgejo host key and reads the `hestia` configuration from `nix/`. It applies updates from `main`. Its default branch for tests is `testing-hestia`.

## HAOS VM

Hestia runs Incus with two host bridges. The bridge `br-lab` joins VLAN 1099 and holds the address of hestia. The bridge `br-iot` joins VLAN 1152 and has no address, so the host does not answer on the IoT network. The VM attaches to both bridges. Run these commands on hestia as `exikle`.

1. Download the Home Assistant OS image for x86-64 VMs and its checksum file. Replace `18.4` with the release that you want.

    ```sh
    mkdir -p /var/tmp/haos && cd /var/tmp/haos
    curl -fLO https://github.com/home-assistant/operating-system/releases/download/18.4/haos_ova-18.4.qcow2.xz
    curl -fLO https://github.com/home-assistant/operating-system/releases/download/18.4/SHA256SUMS
    sha256sum -c --ignore-missing SHA256SUMS
    xz -dk haos_ova-18.4.qcow2.xz
    ```

2. Import the qcow2 file as an Incus VM image. Incus reads a split image: a metadata tarball and a qcow2 root disk.

    ```sh
    printf 'architecture: x86_64\ncreation_date: %s\nproperties:\n  os: HAOS\n  release: "18.4"\n' "$(date +%s)" > metadata.yaml
    tar -cJf metadata.tar.xz metadata.yaml
    incus image import metadata.tar.xz haos_ova-18.4.qcow2 --alias haos-18.4
    ```

3. Create the VM with 2 vCPUs, 4 GiB of memory, a 32 GiB root disk and Secure Boot off.

    ```sh
    incus init haos-18.4 haos --vm -c limits.cpu=2 -c limits.memory=4GiB -c security.secureboot=false -d root,size=32GiB
    ```

4. Add the two network cards with fixed MAC addresses.

    ```sh
    incus config device add haos eth0 nic nictype=bridged parent=br-lab hwaddr=02:48:41:4f:53:01 name=eth0
    incus config device add haos eth1 nic nictype=bridged parent=br-iot hwaddr=02:48:41:4f:53:02 name=eth1
    ```

5. Start the VM and delete the large files.

    ```sh
    incus start haos
    rm /var/tmp/haos/haos_ova-18.4.qcow2
    ```

6. Find the LAB address. The VM answers with its MAC address `02:48:41:4f:53:01` on `br-lab`. Run `sudo tcpdump -i br-lab -n -e -c 5 ether host 02:48:41:4f:53:01` on hestia and read the `10.10.99.x` address.

7. Open `http://<lab-address>:8123/` from another host on the LAB network. The server redirects to the onboarding page. Do not finish onboarding until you move the data that you want to keep.

Set the VM networks in the HAOS CLI. Run `incus console haos`, log in as `root`, and run these commands. Press `ctrl+a` then `q` to leave the console.

```sh
ha network update enp5s0 --ipv4-method auto --ipv6-method disabled
ha network update enp6s0 --ipv4-method static --ipv4-address 10.10.152.30/24 --ipv6-method auto
```

The card `enp5s0` is `eth0` on `br-lab`. It gets its address from DHCP and holds the default route. The card `enp6s0` is `eth1` on `br-iot`. It has a fixed address and no gateway.

Hestia does not answer on the IoT network, so a ping from hestia to the IoT address of the VM fails by design. Test it from another host that can reach VLAN 1152.
