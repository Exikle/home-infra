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

## Forgejo theme

Forgejo uses the [GitHub theme](https://github.com/whereareiam/forgejo-github-theme) with its templates and wording.
Update the theme when you update Forgejo. Make sure that the theme release notes name the Forgejo major version.
Set the release version and its three hashes together in `homelab.forgejo.githubTheme`.

## Forgejo

The cutover from container 105 on pantheon to hestia finished on 2026-12-11. The steps below record that move.
The boot fix removed the approval marker requirement. Forgejo and Git SSH now start at boot without the marker.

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
8. Pause Forgejo runners and Renovate. Wait for running jobs and Git writes to finish.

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

Install `copy.sh` and `verify.sh` from [`nix/hosts/hestia/forgejo-cutover/`](../../nix/hosts/hestia/forgejo-cutover/)
under `/var/lib/forgejo-source-reference/` on hestia. Set owner `root` and mode `0700`.
Rehearse from Arcana with the same commands as below, with `--rehearsal` on both scripts.
Keep container 105 live. Keep Forgejo and Git SSH inactive on hestia.
The rehearsal copies repos and packages but writes SQLite to `forgejo.db-rehearsal`.
If a live push changes refs during the rehearsal, review the diff and repeat the copy and verification.
The rehearsal reports differences in database row counts. The final copy requires those counts to match.

### Move the service

The lead notifies all active Paseo sessions before you stop Forgejo.

From Arcana, stop Forgejo on container 105. Keep the container reachable for the copy.

```sh
ssh root@10.10.99.24 'systemctl stop forgejo.service && test "$(systemctl show forgejo.service -p ActiveState --value)" = inactive'
```

From Arcana, run the installed copy script. Stop unless it exits zero and ends with `COPY COMPLETE`.
The script logs the commands and transfer totals on hestia in `cutover-copy-*.log` under the source reference directory.

```sh
ssh -n -A -S none -o BatchMode=yes -o StrictHostKeyChecking=yes exikle@10.10.99.204 \
  'sudo -n --preserve-env=SSH_AUTH_SOCK /var/lib/forgejo-source-reference/copy.sh'
```

From Arcana, run the installed verification script. Stop unless it exits zero and ends with `VERIFY OK`.
It compares repository refs, package file paths and sizes, and database row counts. It also runs SQLite `quick_check`.

```sh
ssh -n -A -S none -o BatchMode=yes -o StrictHostKeyChecking=yes exikle@10.10.99.204 \
  'sudo -n --preserve-env=SSH_AUTH_SOCK /var/lib/forgejo-source-reference/verify.sh'
```

On hestia, run the offline check on the final copy. Read the output before you continue.
The copied `authorized_keys` paths are the only expected error.

```sh
sudo bash /var/lib/forgejo-source-reference/cutover-rehearsal.sh \
  /var/lib/forgejo-source-reference/cutover-system
```

After both scripts and the offline check pass, shut down container 105 on pantheon. Disable boot and disconnect `net0` without changing its other values.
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
Resume the runners and Renovate. The lead notifies the active Paseo sessions to re-push.

### What went wrong on 2026-12-11

The first SSH command inside the copy heredoc read the rest of the script from standard input.
It exited zero, but no copy ran. Hestia served stale repositories.
Forgejo also removed unreferenced package blobs from the Atlas copy at startup.
Hestia now runs package cleanup on the midnight schedule, not at startup.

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

### Move the database to PostgreSQL

Forgejo has no supported SQLite to PostgreSQL path. `forgejo dump --database postgres` only picks the SQL syntax of the dump.
The script [`to-postgres.sh`](../../nix/hosts/hestia/forgejo-cutover/to-postgres.sh) uses `forgejo migrate` to create the schema and pgloader 3.6.9 to load data only.
The SQLite file at `/var/lib/forgejo/data/forgejo.db` is never changed. It stays in place as the rollback.

The script takes one argument:

- `rehearsal` writes to the scratch database `forgejo_rehearsal`. It drops and recreates that database. Forgejo must be running and keeps serving.
- `final` writes to the empty database `forgejo`. Forgejo and Git SSH must be stopped. The script refuses to run otherwise.

Both modes take a consistent snapshot with the SQLite backup API. They run `forgejo migrate` and `doctor check --all` with the temporary configuration `PrivateNetwork=yes`, so neither touches the network.
The script also checks that the target has 131 tables, the same index and constraint counts after the load, and that every sequence is above the highest id of its table.
It fails on any row count or id sum difference that is not listed below.

Copy the script to hestia, make sure that the hashes match, then run it as root:

```sh
sha256sum nix/hosts/hestia/forgejo-cutover/to-postgres.sh
scp nix/hosts/hestia/forgejo-cutover/to-postgres.sh exikle@10.10.99.204:/tmp/to-postgres.sh
ssh exikle@10.10.99.204 'sha256sum /tmp/to-postgres.sh'
```

```sh
sudo systemd-run --unit=forgejo-pg-convert --collect --quiet -p RuntimeMaxSec=2400 \
  -p Environment=PATH=/run/current-system/sw/bin:/run/wrappers/bin \
  -p Environment=EXPECTED_SHA256=<sha256 of the script> \
  -p StandardOutput=file:/tmp/forgejo-pg-convert.out -p StandardError=file:/tmp/forgejo-pg-convert.out \
  /run/current-system/sw/bin/nix shell nixpkgs#pgloader nixpkgs#sqlite nixpkgs#python3 nixpkgs#zstd \
  --command /run/current-system/sw/bin/bash /tmp/to-postgres.sh rehearsal
```

Replace `rehearsal` with `final` during the outage, after `systemctl stop forgejo.service sshd-git.service`.
Read `/tmp/forgejo-pg-convert.out`. Stop unless it contains `CONVERSION COMPLETE` and `unexpected differences: 0`.
The `doctor` step prints errors for `authorized_keys`. They are also present when the same check runs against the SQLite copy, because the temporary work path holds the copied file. Compare against the SQLite baseline that the script prints.
Do not start Forgejo on PostgreSQL if anything else differs.

pgloader 3.6.9 from nixpkgs has a fixed 1 GiB heap by default, and it hangs when the heap runs out. The script passes `--dynamic-space-size 6144`. Do not remove it.

#### What the script leaves out

- `lost_and_found` is the output of a SQLite `.recover` run on a damaged database. Forgejo never uses it, and the source of 17.0.2 does not mention it. CT 105's backup of 2026-08-30 already holds all 74,523 rows. They are old Actions records (tasks, steps and outputs). The IDs of these records are not in the current tables. The script exports the table with `.dump` and checks that a throwaway restore returns the same row count.
- `sqlite_stat1` is SQLite's own statistics table. PostgreSQL has no matching table.
- `action_run_job` rows 292 and 298 are corrupt. They hold bytes that are not valid UTF-8 and nonsense numbers. pgloader stops on them. They are in every backup back to 2026-10-18. No task refers to them. The script deletes exactly these two ids from a copy (`load.db`), after it checks that they still have the expected run and status. It does not change the snapshot. The two jobs belong to runs 95 and 96 of `Exikle/home-infra`. The UI shows these as runs #85 (`flux-local.yaml`) and #86 (`image-pull.yaml`), created on 2026-05-20 for the Renovate update of image `ghcr.io/renovatebot/renovate` from 43.186.7 to 43.186.8. After the switch, open both runs in the UI. Each run shows one job fewer than before.

The row count check allows only one difference: `action_run_job` has two rows fewer, and its id sum is lower by 590.
Two other `action_run_job` rows (ids 24 and 25) already point at runs that do not exist. This is the same in the SQLite snapshot, and the script expects it.

#### Private copies

The script writes both files to `/var/lib/forgejo-source-reference/` in `final` mode, with a timestamp in the name (root, mode 0600). In `rehearsal` mode it writes them to its temporary folder and deletes them. Record the sha256 sums that it prints.

| File                                              | sha256                                                             |
| ------------------------------------------------- | ------------------------------------------------------------------ |
| `lost_and_found-2026-12-11T172542Z.sql.zst`       | `94d9870c98aa969244a03795d93d62a3ad3afb51880c2f483423166cecfc074f` |
| `forgejo-pre-postgres-2026-12-11T172542Z.sqlite3` | `11df240e963dee03d43e9361f092a9be82de2da52f7ee3f7af74f6d6d1740be1` |

These two files come from the first preparation run. The `.sql.zst` sum is the same in every run because the table does not change. The full snapshot differs on each run.
Keep both files until two weeks after the switch.

#### Duration of the rehearsal

The script took 88 s in total on 2026-12-11 with Forgejo running. The part that matters during the outage is 50 s: snapshot, export, migrate, load, sequences and checks. The two `doctor` runs take 38 s more. A snapshot of a database that Forgejo is not writing to takes about 3 s.
Plan an outage of five minutes for the conversion, plus the time to apply the new Nix generation and to run the checks.

### Switch Forgejo to PostgreSQL

The Nix change is not on `main`. Keep it off `main` until the switch works, because comin applies anything that reaches `main`.
It is a patch on Arcana: `/tmp/opencode/hestia-forgejo-postgres.patch`. The patch applies to `nix/hosts/hestia/configuration.nix`.
If `main` changes under `nix/`, apply the patch again, rebuild, and replace the pin before the switch.

The patch makes four changes:

- `services.forgejo.database` becomes `type = "postgres"`, `createDatabase = false`, `name = "forgejo"`, `user = "forgejo"` and `socket = "/run/postgresql"`. `createDatabase = false` stops the module from creating the database, so the socket must be set by hand. The old `database.path` is gone from the configuration. The SQLite file stays on disk.
- `systemd.services.forgejo.requires = [ "postgresql.target" ]`. The module sets `After=postgresql.target` but sets `Requires=` only when `createDatabase` is true.
- `services.postgresql.identMap = "forgejo git forgejo"` maps the Unix user `git` to the role `forgejo`.
- `services.postgresql.authentication = lib.mkBefore "local forgejo forgejo peer map=forgejo"`. This is the only new rule. It applies to database `forgejo`, role `forgejo` and the socket. `mkBefore` puts it above the default rules in `pg_hba.conf`.

The build is pinned on hestia as `/var/lib/forgejo-source-reference/postgres-system`, and the running system as `pre-postgres-system`.
To rebuild, use the Nix container on Arcana (`docker.io/nixos/nix:latest`, a Podman volume for `/nix`), build `nixosConfigurations.hestia.config.system.build.toplevel` from `nix/`, then `nix-store --export` the closure and `sudo nix-store --import` it on hestia.
Compare the build with the running system before the switch. Only `forgejo.service` and `postgresql.service` may differ. `switch-to-configuration dry-activate` must list only those two units.

Make sure that the pinned store path is the one you expect:

```sh
sudo readlink -f /var/lib/forgejo-source-reference/postgres-system
sudo readlink -f /var/lib/forgejo-source-reference/pre-postgres-system
readlink -f /run/current-system
```

The switch restarts PostgreSQL once. This does not change any data. The restart loads the new `pg_hba.conf` and `pg_ident.conf`.
`switch-to-configuration dry-activate` lists `forgejo.service` and `postgresql.service` as the units that it stops and starts. It lists Forgejo only because Forgejo is running now. In the sequence below, Forgejo is already stopped when the switch runs.

#### The sequence

1. The lead notifies all active Paseo sessions. Wait for the go.
2. On hestia, stop comin first. The switch must not race with a deploy.
   Then stop Git SSH and Forgejo, and make sure that both are inactive:

    ```sh
    sudo systemctl stop comin.service
    sudo systemctl stop sshd-git.service forgejo.service
    systemctl is-active sshd-git.service forgejo.service
    ```

3. Run `to-postgres.sh final` as in [Move the database to PostgreSQL](#move-the-database-to-postgresql).
   The output must contain `CONVERSION COMPLETE` and `unexpected differences: 0`. If it does not, go to step 9 now. The old system still has SQLite and nothing else changed.
   The script keeps its two private copies in `/var/lib/forgejo-source-reference/`. Record the sha256 sums that it prints.
4. Switch to the pinned build. Use the same pattern as the cutover, in a transient unit:

    ```sh
    set -euo pipefail
    new=$(sudo readlink -f /var/lib/forgejo-source-reference/postgres-system)
    test -x "$new/bin/switch-to-configuration"
    sudo nix-env --profile /nix/var/nix/profiles/system --set "$new"
    sudo systemd-run --wait --unit=hestia-forgejo-postgres-switch "$new/bin/switch-to-configuration" switch
    ```

    During the cutover, `switch-to-configuration` restarted PostgreSQL but did not start Forgejo or Git SSH. The boot fix now enables both services in `multi-user.target`. This was the cutover check:

    ```sh
    systemctl is-active postgresql.service forgejo.service sshd-git.service
    ip -br -4 address show br-lab
    ss -ltn
    ```

    `postgresql.service` must be active, and `br-lab` must hold both addresses. Only the admin SSH may listen on port 22.

5. Start Forgejo, wait for health, then start Git SSH:

    ```sh
    sudo systemctl start forgejo.service
    curl --fail --retry 12 --retry-connrefused --retry-delay 2 --max-time 5 http://10.10.99.24:3000/api/healthz
    curl --fail --retry 12 --retry-delay 2 --max-time 5 https://git.dcunha.io/api/healthz
    sudo systemctl start sshd-git.service
    ```

    If Forgejo does not start, read `journalctl -u forgejo.service -n 50`. A `Peer authentication failed` line means that `pg_hba.conf` did not load. Go to step 9.

6. Run the checks. Stop at the first failure and go to step 9:
    - The rendered configuration has `DB_TYPE=postgres`, `HOST=/run/postgresql`, `NAME=forgejo`, `USER=forgejo` and no password:

        ```sh
        sudo awk '/^\[database\]/{f=1;print;next} /^\[/{f=0} f' /var/lib/forgejo/custom/conf/app.ini
        ```

    - Forgejo uses PostgreSQL. This must print `forgejo` and a number above zero:

        ```sh
        sudo -u postgres psql -h /run/postgresql -d forgejo -Atc "select current_database(), count(*) from pg_stat_activity where datname = 'forgejo'"
        ```

    - SSH and HTTPS reads, from Arcana:

        ```sh
        GIT_SSH_COMMAND='ssh -o StrictHostKeyChecking=yes' git ls-remote ssh://git@git.dcunha.io/Exikle/home-infra.git HEAD
        git ls-remote https://git.dcunha.io/Exikle/home-infra.git HEAD
        ```

    - A registry manifest pull. Use an image that the clusters already pull, for example `git.dcunha.io/exikle/alcove`:

        ```sh
        crane manifest git.dcunha.io/exikle/alcove:latest >/dev/null && echo manifest ok
        ```

        Use a tag that exists. If `latest` is missing, use `crane ls git.dcunha.io/exikle/alcove`.

    - The login page returns 200: `curl -s -o /dev/null -w '%{http_code}\n' https://git.dcunha.io/user/login`.
    - A write. Push to a test repository, and make sure that the push shows in the UI.
    - Open the two repaired runs in the UI: runs #85 and #86 of `Exikle/home-infra`. They are runs 95 and 96 in the database. Each run shows one job fewer than before. This is expected.
7. Land the Nix change. Apply the patch in a worktree, commit it signed, and push to `main` by fast-forward only:

    ```sh
    git apply /tmp/opencode/hestia-forgejo-postgres.patch
    ```

    Use `chore` or `feat` with the scope `hestia`. On hestia, start comin and make sure that it reports the same store path as the pin:

    ```sh
    sudo systemctl start comin.service
    sudo comin fetch
    sudo comin status
    sudo readlink -f /var/lib/forgejo-source-reference/postgres-system
    ```

    `comin status` must show the new commit with an `Outpath` that is equal to the pin. If it differs, comin builds another system and may restart Forgejo. Stop and compare the two builds with `nix store diff-closures` before you accept it.

8. Resume the runners and Renovate. The lead notifies the active Paseo sessions to re-push. Keep the SQLite file and both private copies for two weeks.
9. Roll back. This works at any point after the stop. SQLite has not been changed, and the old build still points at it.

    ```sh
    set -euo pipefail
    sudo systemctl stop comin.service sshd-git.service forgejo.service
    previous=$(sudo readlink -f /var/lib/forgejo-source-reference/pre-postgres-system)
    test -x "$previous/bin/switch-to-configuration"
    sudo nix-env --profile /nix/var/nix/profiles/system --set "$previous"
    sudo systemd-run --wait --unit=hestia-forgejo-postgres-rollback "$previous/bin/switch-to-configuration" switch
    sudo systemctl start forgejo.service
    curl --fail --retry 12 --retry-connrefused --retry-delay 2 --max-time 5 http://10.10.99.24:3000/api/healthz
    sudo systemctl start sshd-git.service
    ```

    If you pushed the Nix commit already, revert it on `main` before you start comin. Repeat the health and Git checks. Then start comin.
    The `forgejo` PostgreSQL database keeps the converted data. To convert again, drop and recreate it first: `to-postgres.sh final` refuses to run on a database that has tables.
    Writes that reached PostgreSQL after step 5 are not in SQLite. If Forgejo ran on PostgreSQL for a while, do not roll back silently. Tell the lead first.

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
