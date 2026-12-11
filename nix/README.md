# NixOS on hestia

This flake pins the inputs to the NixOS build for hestia. The host runs no apps. Comin pulls and applies system updates from Git.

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

From the repo root on a machine with Nix and access to the installer's SSH key, run this command. Replace `<ip>` with the installer IP address.

```sh
nix run github:nix-community/nixos-anywhere -- --flake 'path:./nix#hestia' --target-host root@<ip>
```

Remove the USB stick after installation. Boot from the SATA disk. Log in at `exikle@10.10.99.204` with your SSH key. The installed system uses VLAN 1099 on `eno1`. If SSH does not connect, use the local console to inspect the boot and network status. Run `sudo tailscale up` on hestia if you want to sign in to Tailscale.

## Enable updates from Forgejo

Make sure that `main` contains the final disk, hardware and boot configuration before you add the deploy key. A deploy key gives this host access to one repository.

1. On hestia, create `/var/lib/comin` as root with mode `0700`.
2. Generate a dedicated SSH key on hestia. Save it at `/var/lib/comin/deploy-key` with owner `root` and mode `0600`. Do not set a passphrase. Comin cannot prompt for it.
3. Add only the public key to `Exikle/home-infra` in Forgejo as a read-only deploy key.
4. Run `sudo systemctl restart comin` on hestia.
5. Run `sudo journalctl -u comin -b` on hestia. Make sure that comin can fetch `main` from Forgejo.

Keep the private key off Git and out of the installer image. Comin verifies the pinned Forgejo host key and reads the `hestia` configuration from `nix/`. It applies updates from `main`. Its default branch for tests is `testing-hestia`.
