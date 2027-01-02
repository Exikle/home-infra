# Ansible — home-infra

This file covers the `ansible/` tree. That tree holds every machine in the house that has an
_operating system_ to configure. `ansible/README.md` covers how to run it. This file gives the
reasons and the traps.

## Scope — what belongs here

| Host                      | What Ansible owns                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `pantheon` (10.10.99.104) | The Proxmox host OS: ZFS dataset properties (`roles/zfs`), monitoring (`roles/node_exporter`, `roles/smartctl_exporter`, `roles/alertmanager_notify`), the daily `/etc` backup (`roles/pve_etc_backup`), tap and net tuning, `lldpd`, and the nightly off-site mirror of `/bulkpool/backups` to atlas (`roles/offsite_backup`). `playbooks/pantheon.yml` applies only these. Some files are managed by hand on the host and are in no repo: apt `.sources`, `sshd_config.d/10-hardening.conf`, `modprobe.d/zfs.conf` (ARC cap), `/etc/network/interfaces`, and the PCI mappings. There is no NUT (no UPS) and no `ssacli` (the HBA is LSI, not Smart Array). These files must still move into roles. Until then, the daily `/etc` tarball on `bulkpool` is the only copy. |
| `atlas` (10.10.99.100)    | TrueNAS: the netdata `[web]` bind in `/etc/netdata/netdata.conf` and its POSTINIT restore hook (`roles/netdata_exporter`). `playbooks/atlas.yml` applies only these. Tofu owns the datasets, the NFS shares and the snapshot and scrub tasks (`terraform/stacks/truenas`). Neither tool manages the `media` SMB share. `terraform/stacks/truenas/main.tf` gives the reason.                                                                                                                                                                                                                                                                                                                                                                                               |
| `ucg-max` (10.10.99.1)    | The UCG Max gateway: the Tailscale subnet router (`roles/ucg_tailscale`, `playbooks/ucg-max.yml`). See the UCG Max section below. UniFi owns everything else on the box.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `crs309` (10.10.99.2)     | The Mikrotik switch: inventory only, no playbook. Tofu owns its configuration (`terraform/stacks/mikrotik`).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |

## What does NOT belong here

- Talos nodes. They have no SSH, no package manager and no Python interpreter. A `command:`
  wrapper around `talosctl` uses Ansible as a shell script, and it gives none of the value of
  Ansible. The Talos machine configuration _is_ the declarative state
  (`mise run //kube/clusters/artemis/talos:render-config`).
- Anything inside Kubernetes. Flux owns it.
- Restore drills and runbooks. They are interactive procedures with branches, and they need human
  judgment. That is the opposite of convergent state. They stay as mise tasks and in
  `.agents/skills/`.
- Arcana (Arch desktop) and grimoire (CachyOS laptop). `~/.dotfiles` owns their setup.
- Windows. The WinRM setup costs more than it saves.
- The WSL2 dev machine. mise owns both its dotfiles and its tools. mise manages the dotfiles with
  `symlink-each` in `~/dotfiles/mise.toml`, and you apply them with
  `mise bootstrap dotfiles apply`. The only real gap is system configuration that needs sudo
  (`/etc/wsl.conf`, linuxbrew removal). The post-dotfiles hooks of mise cover that gap, so the box
  does not get a third owner.

## Exporters on pantheon

`node_exporter`, `smartctl_exporter` and `alertmanager_notify` each have a tag with the same name.
Use it, so that a monitoring change does not also run the ZFS, network and backup roles:

```bash
mise run //ansible:check pantheon --tags node_exporter
mise run --yes //ansible:apply pantheon --tags node_exporter
```

`pve_etc_backup` also has its own tag. On a rebuilt host, apply `alertmanager_notify` first. Without it,
a failed backup sends no alert.

A merged version bump changes nothing on pantheon until you apply the role. So Renovate does not
automerge these two pins (`.renovate/apps/pantheon-exporters.json5`). Before that rule, a bump merged
on its own and pantheon stayed on the old version. Apply the role after each merge.

Check mode skips the unpack step, because the archive is not downloaded in check mode.

A `git revert` does not undo an apply. Before you apply a new version, keep the running files on
pantheon:

```bash
cp -a /usr/local/bin/node_exporter /root/node_exporter.bak
cp -a /etc/systemd/system/node_exporter.service /root/node_exporter.service.bak
```

To undo, move both files back, then run `systemctl daemon-reload` and
`systemctl restart node_exporter`. Delete the copies when the new version works.
Do the same with `smartctl_exporter`. Copy its binary too, because the check run does not show that
the binary changes.

For `alertmanager_notify`, first copy the files that the check run shows as changed. Keep the copy of a
zedlet out of `/etc/zfs/zed.d`, or ZED can run it. To undo, move the files back and delete each new link.
Then run `systemctl daemon-reload` if the unit changed, and `systemctl restart zfs-zed` if a link changed.
A changed script needs no restart, because ZED starts it again for each event.

For the Proxmox notification settings, first save the output of these commands in files with mode 0600:

```sh
pvesh get /cluster/notifications/endpoints/webhook --output-format json
pvesh get /cluster/notifications/matchers --output-format json
```

The role does not change a webhook's secret. To undo, set the old values with `pvesh set`, and remove each option that was not there before
with `--delete <option>`. If a matcher or webhook is new, delete it with `pvesh delete`, the matcher
first.

Before the role restarts `zfs-zed`, it waits up to two minutes for alerts that are still being sent. If
that wait fails, run `systemctl restart zfs-zed` later. The next run of the role does not do it.

## Collections

`ansible/requirements.yml` pins an exact version of each collection, and Renovate bumps the pins
(`terraform.md` § Renovate). `mise run //ansible:deps` installs the pinned versions into the
gitignored `collections` directory under `ansible`. In a fresh worktree, that directory does not
exist until you run the command. Run it again after a bump merges.

No role uses a `proxmox_*` module today. If you add one, use `community.proxmox`, not the
deprecated redirects in `community.general`.

`arensb.truenas` is the only usable TrueNAS collection. It does _not_ call the REST API from the
control node. It runs on the box over SSH and calls `midclt` in a shell, so `atlas` needs SSH
access. It has no modules for replication tasks, cloud sync or Apps. It covers snapshot tasks but
not replication.

## The UCG Max role — Tailscale on a box UniFi owns

UniFi has no native Tailscale. `roles/ucg_tailscale` installs the community package
[`SierraSoftworks/tailscale-unifi`](https://github.com/SierraSoftworks/tailscale-unifi), so that
the gateway can be a subnet router to the tailnet. The team applied it on 2026-10-02 against
Headscale. `host_vars/ucg-max.yml` sets `ucg_tailscale_up: true` and the login server. So a plain
`mise run //ansible:apply ucg-max` also brings the node up. It also applies again any pref that
drifted (routes, hostname, SNAT). The role default stays `ucg_tailscale_up: false`.

- The role pins a version. It does not use `curl | sh latest`. The role does what the upstream
  `install.sh` does: it unpacks the release tarball into `/data`, then runs `manage.sh install`.
  But it uses a pinned tag. The tarball has no version file, so the role writes
  `/data/tailscale/.tailscale-unifi-version`. To find the pinned tag, run
  `grep unifi_version: ansible/roles/ucg_tailscale/defaults/main.yml`. That pins only the
  _wrapper_. The `tailscale` .deb itself follows the upstream `TAILSCALE_AUTOUPDATE` (daily, on by
  default), unless you set `ucg_tailscale_package_version`.
- A firmware update can remove the install. The package lives in `/data`, which survives. But the
  `.deb` goes into the overlay root. The upstream `tailscale-install.timer` runs
  `manage.sh on-boot` after boot and once a day, and it installs the package again. This has
  failed before (upstream issues #38, #96, #118). So after every UniFi OS update, watch whether the
  tunnel is reachable. Do not trust the timer. The prefs (login server, routes) live in
  `/data/tailscale/tailscaled.state`, and they survive a reinstall.
- Configuration changes go through `manage.sh install!`, not `restart`. The `TS_*` lines in
  `tailscale-env` reach `/etc/default/tailscaled` only during install, so the handler runs
  `install!`. That runs apt, so the gateway needs internet access for the handler to succeed.
- `TS_TUN_DISABLE_TCP_GRO=1` works around the TSO engine of the UCG Max LAN port. That engine
  damages the GRO super-packets of Tailscale. Without the setting, subnet-router TCP drops to
  hundreds of kbps while ping looks normal (upstream issue #205).
- Kernel (TUN) mode is required. Userspace mode NATs everything, and it cannot route from the LAN to
  the tailnet. When `/dev/net/tun` is missing, upstream silently falls back to userspace. The role
  fails instead.
- `--snat-subnet-routes=false` keeps the real LAN source IPs on the far side. You must set it on
  _both_ subnet routers. Each router must also accept the routes of the other. If not, return
  traffic breaks (upstream issue #161). `--accept-dns=false` stops Tailscale from taking over the
  dnsmasq of UniFi.
- dnsmasq must also listen on `tailscale0`. If not, split DNS fails for every Headscale client.
  UniFi runs dnsmasq with `bind-dynamic` and an `interface=` list that holds only the LAN bridges.
  So dnsmasq ignores (UDP) or resets (TCP) a `dcunha.io` query that comes in over the tailnet. The
  role installs `dnsmasq-tailscale.{service,path}`. These units write `interface=tailscale0` to
  `/run/dnsmasq.dhcp.conf.d/zz-tailscale.conf`. They restart dnsmasq only when the file was
  missing. `/run` is tmpfs, so the path unit applies the file again after boot. It also does this
  each time UniFi rewrites its dnsmasq configuration. Each new apply causes a DNS gap of about 1 s
  on the LAN. To make sure that it works, run `ss -lun | grep ':53'` on the UCG. The output must
  list the `100.64.x` address.
- The role clamps TCP MSS across `tailscale0`. Without the clamp, Frostlink pods stall for about
  7 s on every TLS handshake to an Artemis LoadBalancer IP. This is the cause, from a packet
  capture on 2026-10-03:
    1. Pods have MTU 1500. Their SYNs leave the VPS through a BPF redirect that skips netfilter, so
       they advertise MSS 1460.
    2. Envoy on `.90`/`.98` then sends 1500-byte segments.
    3. The UCG answers `need to frag (mtu 1280)`, but the Cilium-LB VIP never acts on it.
    4. TCP recovers only after 1+2+4 s of retransmits.

    The role installs `tailscale-mss.{service,timer}`. They add two `mangle FORWARD` TCPMSS rules:
    `-i tailscale0` set to 1240, and `-o tailscale0` clamp-to-pmtu. iptables is not persistent, and
    UniFi rewrites its rules. So the timer adds the rules again every minute. To make sure that they
    are there, run `iptables -t mangle -S FORWARD | grep TCPMSS`.

- `tailscale up` is made idempotent by comparison. The role reads `tailscale status --json` and
  `tailscale debug prefs`. It runs `tailscale up --reset …` only when the node is logged out or a
  pref drifted. The 1Password lookup is in the `vars` of that task, so it resolves only when the
  task runs. A check run with `ucg_tailscale_up: false` does not need the item to exist.
- The tag comes from the pre-auth key, never from `--advertise-tags`. Create the key with
  `headscale preauthkeys create --user <id> --tags tag:home-router`. On a pre-auth-key
  registration, Headscale rejects _any_ requested tag, even one that is the same as the tag on the
  key. It fails with `requested tags [tag:home-router] are invalid or not permitted`, and the node
  stays logged out. The first real apply hit this on 2026-10-02. The failed attempt does not use up
  the key.
- The key in `infrastructure/headscale` → `ucg-max router` is single-use, and it is already used.
  The role reads it only when the node is logged out (a reset UCG, or a deleted Headscale node). In
  that case, run `mise run --yes //ansible:ucg-authkey <user-id>` before you run the role again.
  This task makes a 1-hour key on Frostlink. It writes the key to the `UCG_AUTHKEY` field of that
  item, and it does not print it.
- `ucg_tailscale_login_server` has no default on purpose. If it is not set, `tailscale up` joins
  Tailscale SaaS. The role asserts that it is set before it runs `up`.
- The role probes for Python and does not assume that it is there. It is not documented whether
  UniFi OS ships `python3`. The playbook runs with `gather_facts: false`. The first task of the role
  is a `raw` probe, which fails with a clear message if Python is missing. If that probe ever
  fails, do not run `apt install python3`. The package goes into the overlay that a firmware
  update replaces.
- One step is manual, not Ansible. Turn off the IPS category "Peer to Peer and Dark Web"
  (Network → Security → Protection). If it is on, it can block NAT traversal to the VPS. This is
  UniFi controller configuration, outside this role.
- The zone firewall of UniFi cannot see `tailscale0`, because UniFi does not manage that interface.
  Access control for the routes lives in the Headscale policy, not in ZBF.

## Secrets

`ansible/README.md` § Secrets has the lookup form and the `op://` trap, and it wins. Do not use
ansible-vault. `AGENTS.md` rule 3 (1Password only, no SOPS) wins.

## The netdata.conf chore, solved properly

TrueNAS removes `/etc/netdata/netdata.conf` on every update. If you only write the file again from
a template, the next update removes it again.

This is how netdata data reaches the cluster now. Nothing is pushed. The VMStaticScrape
`observability/netdata-atlas`
(`kube/clusters/artemis/apps/observability/victoria/agent/vmstaticscrape.yaml`) scrapes the
Prometheus endpoint of netdata, `10.10.99.100:19999/api/v1/allmetrics?format=prometheus`, as
`job=netdata, instance=atlas`. That endpoint exists only because the role rewrites the `[web]`
section of `/etc/netdata/netdata.conf` to bind `10.10.99.100:19999` (`netdata_exporter_bind`). The
role also keeps the loopback bind that the TrueNAS Reporting tab reads. A TrueNAS update removes
this section too.

`exporting.conf` does not belong to the role. The TrueNAS middleware renders it from Reporting →
Exporters (`midclt call reporting.exporters.query`). No exporter is configured there.

`roles/netdata_exporter` is the fix. The canonical configuration and a restore script live on a
dataset (`/mnt/atlas/config/netdata/`). They must not live in `/etc`, because an update replaces
`/etc`. `arensb.truenas.initscript` registers the script as POSTINIT, so the box repairs itself at
boot.

`arensb.truenas.initscript` is not idempotent on TrueNAS 25.04. A second run fails with
`Module failed: 'script_text'` on an entry that already exists. So the role first queries
`initshutdownscript.query` through `midclt`. It calls the module only when the entry is absent. The
module parameters also differ from what the docs suggest. It takes `cmd`, `name`, `when`, `state`
and `timeout`. It has no `type` or `enabled`.

## Apply by hand, never from CI

Ansible pushes changes, and it is not transactional. A half-applied run against the only hypervisor
in the house leaves it in an unknown state. No reconcile loop exists to repair it. Flux can apply
all the time because Kubernetes repairs itself. Bare metal does not. An unattended run after a
Renovate bump can reboot the box that holds the ZFS pools.

Always run `mise run //ansible:check <playbook>` first. Modules without check-mode support skip, or
they report wrong results. So a clean check run is a strong sign, but it is not proof.

Nothing runs Ansible in CI. Run the lint and the syntax check by hand, with
`mise run //ansible:lint` and `mise run //ansible:syntax-check`. A human applies from the laptop.

## Traps

- A run through the `!` prefix of Claude Code can half-apply and then report failure. Ansible
  refuses non-blocking stdio (`ERROR: Ansible requires blocking IO on stdin/stdout/stderr`). But
  that guard lives in the display layer, so it can fire _after_ tasks already changed the host.
  The play stopped, so its handlers never ran, and nothing restarts the service. The next run finds
  the configuration already correct, so it has nothing to notify either.

    Treat that error as an unknown partial apply, never as a no-op. Run again. Then make sure that
    the service actually restarted. Do not trust the recap. If you redirect the output to a file
    (`> out 2>&1`), the handles are blocking and the error does not occur. A normal terminal tab
    does not have this problem.

- TrueNAS keeps the SSH keys of root in its middleware, not in `authorized_keys`. An update removes
  a key that you write to the file. `roles/offsite_backup` adds its key through `midclt user.update`
  (`files/authorize-key.py`, delegated to atlas). The key is behind `command="rrsync …",restrict`,
  so it can write only under `/mnt/atlas/backups/pantheon`.
- Do not create Proxmox guests with Ansible. Tofu owns guest creation, and Ansible configures what
  is inside the guests. Two creators always cause drift.
- If you add an LXC guest to the inventory, set `ansible_user: root` on it. LXC containers have no
  cloud-init, so unlike the VMs they get no normal user.
- ZFS: set dataset properties. Never create or destroy pools. Pool operations happen once, and they
  can need a reboot. Write them as a check-and-assert, not as enforced state.
- Run `ansible` directly. You do not need `mise exec`. The shims directory is on PATH through
  `~/.zshenv`, so any tool that you add to `.mise/config.toml` resolves automatically.
- `.mise/config.toml` sets `ANSIBLE_CONFIG` and the related variables as absolute paths. Without
  them, `ansible` run from the repo root silently uses `/etc/ansible/ansible.cfg`. You then get the
  wrong inventory, the wrong roles path, and no error. The variables are absolute
  (`{{config_root}}/...`), so they work from any directory. The relative paths inside
  `ansible/ansible.cfg` are only a fallback for someone who already ran `cd` into `ansible/`.
- If `ansible` refuses to start with a locale error, read `tooling.md` § mise. It wins.

## Formatting

Ansible YAML goes through the same `oxfmt` pre-commit hook as every other YAML file in the repo.
The team tested this. `ansible-lint` at the `production` profile passes on the output of oxfmt.
oxfmt changes one thing: it splits long inline flow collections across multiple lines. This
applies to both lists (`[a, b, c, ...]`) and mappings (`{k: v, k: v}`).

Use block form, which is normal Ansible style anyway. oxfmt and `ansible-lint` do not agree on how
to indent a split flow collection. So anything that oxfmt splits fails `yaml[indentation]` on the
next lint. oxfmt runs as a pre-commit hook, so that failure comes _after_ a clean pre-commit lint
run. You see it only if you lint the committed state again.
