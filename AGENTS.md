# home-infra — Agent Context

This repo holds the home infrastructure. Two Talos Linux clusters live under `kube/clusters/`,
and Flux CD reconciles each one from the repo:

- Artemis: the homelab cluster, many nodes, at home. Domain `dcunha.io`.
- Frostlink: one node on Oracle Cloud. It is the public front door and the always-on host
  (`oci-node.md`). Domain `frostlink.dev`.

Repo: <https://git.dcunha.io/exikle/home-infra>. GitOps: Flux CD and Flux Operator. Secrets:
1Password ExternalSecret. CNI: Cilium. Ingress: Envoy Gateway (Gateway API, HTTPRoute).

The global rules load from `~/.agents/AGENTS.md` and `~/.agents/rules/`. This file does not
restate them. When a doc and the repo or live cluster disagree on a fact, trust the repo or live
state and tell the user about the stale line. Fix the doc only when that is the task. The
production rule (rule 1) still wins.

The three files below load on every turn. Claude Code follows the `@` imports, and opencode loads
them through `opencode.json`. There is no `CLAUDE.md`, on purpose: Claude Code reads `AGENTS.md`
only when no `CLAUDE.md` exists.

@.agents/instructions/tooling.md
@.agents/instructions/commit-style.md
@.agents/instructions/session.md

## Layout

`kube/` holds everything that Flux deploys. Every app is one folder, `kube/apps/<ns>/<app>/`:
`ks.yaml`, `base/` for what both clusters share, and one folder for each cluster that runs it. Every
namespace lives once, in `kube/apps/<ns>/namespace.yaml`. Lists say what runs where: `kube/base/`
lists the apps that both clusters run, and `kube/clusters/<cluster>/apps/` lists the apps that only
that cluster runs. A change to an app's `base/` or `ks.yaml`, or under `kube/base/` or
`kube/components/`, reaches both clusters in one push. `app-structure.md` § Shared apps has the
file shape and the `${CLUSTER}` wiring, and it wins.

CI builds one Flux artifact per cluster. It holds only `kube/apps/`, `kube/base/`,
`kube/components/` and the Flux folders of that cluster, without the other cluster's app folders. So Flux cannot see `terraform/`, `ansible/`, `talos/`,
`bootstrap/` or the other cluster. Every `spec.path` is relative to the repo root and names a
real folder.

A cluster task names its cluster in its path: `mise run //kube/clusters/artemis:apply-ks` and
`mise run //kube/clusters/frostlink:apply-ks` are different tasks. Most of them come from one
shared file, `kube/clusters/tasks.toml` (`tooling.md` § mise tasks). Each cluster folder sets its own
`KUBECONFIG`, `TALOSCONFIG` and `KUBE_CONTEXT`, and the repo root sets none. Run a cluster task
by its full path. Do not use a bare `kubectl`, because it reaches Artemis with no warning.
Outside a task, pass the context on both clusters: `--context artemis` or
`--context frostlink`.

## The rules that apply to every turn

1. `main` is production. There is no staging cluster, and every push to `main` reaches the
   cluster when CI publishes its artifact. Test a change live before it reaches `main`:
   `mise run //kube/clusters/<cluster>:test-ks <ns> <ks>...` from your worktree. Then check that
   the live deployment works, and land it (`commit-style.md` § Go-ahead says when you
   land on your own and when you wait for the user). If you test by hand, suspend the target
   Kustomization first. `apply-ks` suspends nothing, and a Kustomization that reconciles on its
   own interval silently reverts your edits. The root keeps running.
2. The MCP k8s tools are read-only, and they point at Artemis only. Do not change a cluster
   through an MCP tool, and do not use one for Frostlink (use `kubectl --context frostlink`).
   Changes go through git. During a test, they can also go through the `test-ks` or `apply-ks`
   task of the cluster.
3. Secrets are 1Password ExternalSecrets (`ClusterSecretStore: onepassword-connect`). SOPS is
   fully removed. Do not suggest age encryption or `sops --encrypt`.
4. (Artemis) Pods are dual-stack, but in practice they talk IPv4. Pods get a ULA IPv6 address
   beside IPv4, Services stay IPv4-only unless they opt in, and CoreDNS answers every AAAA query
   with NODATA. An `ENETUNREACH` on IPv6 means that the address did not come from cluster DNS.
   `networking.md` § Dual-stack wins over this line. Frostlink pods are IPv4-only.
5. Cluster traffic uses the in-cluster name, not an external hostname:
   `<app>.<namespace>.svc.cluster.local` or the short form `<app>.<namespace>.svc`.
6. Parked or blocked work becomes a Forgejo issue, not only a journal bullet.
7. Agents edit in a worktree, not in the main checkout. T3 creates it under
   `~/src/.worktrees/home-infra/` on a `<type>/<slug>` branch, where `<type>` is a commit-subject
   type (`feat`, `fix`, `chore`, …), and runs `mise run //:wt:setup` to copy in the gitignored
   files from `.worktreeinclude`. If you start in the main checkout, stop and ask for a T3
   worktree thread. Use one agent per worktree. When the branch is merged, run
   `mise run //:wt:rm <type>/<slug>`, with `--pr <number>` for a squash-merged PR. The hk step
   `agent-main-checkout` refuses agent commits in the main checkout.
8. Frostlink is one node, so a reboot is a full outage. Upgrade it only with
   `mise run //kube/clusters/frostlink/talos:upgrade <version>`, with the user watching. Do not
   run `talosctl upgrade`, `reboot` or `shutdown` against it by hand. Do not type or hand-edit
   its Talos schematic ID. Derive it with
   `mise run //kube/clusters/frostlink/talos:schematic-id` (`oci-talos.md` § Schematic).

`guard-destructive.sh` blocks the destructive verbs in every permission mode. If a guard blocks
you, do not look for another route. Hand the change back as a commit.

## Where everything else is

The client loads `.agents/instructions/` for you. It does not load `.agents/references/`.

- Always loaded: `instructions/tooling.md` (mise tasks, MCP tiers, subagent briefs),
  `instructions/commit-style.md` (test, commit, land, signing) and `instructions/session.md`
  (journal, memini vs `.agents/`).
- Loaded when you touch a matching path (Claude Code `paths:` rules, symlinked into
  `.claude/rules/`): `instructions/cluster-conventions.md` (`kube/{apps,base,components}/**`,
  `kube/clusters/*/{apps,flux}/**`), `instructions/yaml-conventions.md` (the same folders,
  `*.yaml` only) and `instructions/frostlink.md` (`kube/clusters/frostlink/{apps,components}/**`,
  wins over the other two there). If a manifest convention seems absent, make sure that the rule
  loaded before you assume that the convention changed. opencode has no path scoping and loads
  every instruction file.

Read a reference in `.agents/references/` when its subject comes up. Do not read the whole
directory.

- `ansible.md`: host configuration outside Kubernetes (TrueNAS, pantheon, Forgejo).
- `app-structure.md`: the directory shape for a new app, or why one looks odd.
- `atuin.md`: shell history sync, registration, and storage.
- `bootstrap.md`: Artemis rebuild from nothing, or a `.j2` template.
- `ci.md`: a Forgejo workflow, the runner, buildkit, or the `oci-push` Flux artifact.
- `claude-code-setup.md`: a hook, a guard, or a skill/subagent symlink.
- `cliproxyapi.md`: kritika's Claude reviews fail, the Claude login expired, or an app needs
  Claude through cliproxyapi.
- `cortex-mcp.md`: an MCP server misbehaves, or you add one.
- `crowdsec.md`: a ban, a bot challenge or an exemption on any public site.
- `database.md`: Frostlink shared Postgres, pgbouncer, CNPG PKI, primary restarts.
- `flux-patterns.md`: a stuck reconcile, or `dependsOn` across namespaces.
- `gpu.md`: GPUs on Artemis, including the Arc A380.
- `hardware.md`: Artemis, workload sizing, node pinning, parts, or an unexplained stall.
- `hestia.md`: the standalone NixOS host, comin updates, Incus and the Home Assistant OS VM.
- `identity-stack.md`: adding SSO with Zitadel, and per-app auth exceptions.
- `issue-tracking.md`: filing the Forgejo issue that parked work becomes.
- `kopiur.md`: backups and restores.
- `landing.md`: `test-ks` or `land` failed, or `land` stopped halfway (the manual steps).
- `media-stack.md`: the arr stack, cross-seed, download clients, zeroscaler.
- `memini-tuning.md`: memini recall, rerank, the write path, or its LLM budget.
- `memory-config.md`: `.mcp.json` tiers or memini plugin usage.
- `networking.md`: gateways, VLANs, CoreDNS, BGP, Multus. Read it before any RA or DNS change.
- `observability.md`: VictoriaMetrics, Grafana, ServiceMonitors, kromgo.
- `oci-networking.md`: Frostlink VCN, the front door, DNS records, Tailscale access.
- `oci-node.md`: Frostlink node, its namespaces and its known quirks.
- `oci-rebuild.md`: Frostlink rebuild from nothing, helmfile order, network first.
- `oci-talos.md`: Frostlink node configuration, schematic, extensions, the single-node upgrade.
- `openebs-zfs.md`: Frostlink openebs-zfs, snapshot classes, the kopiur restore path.
- `pantheon-networking.md`: pantheon's vNIC/bridge, single-NIC blast radius, tap pps knee.
- `pantheon-zfs.md`: pantheon's ZFS pools, HBA bays, drive intake.
- `planned-shutdown.md`: turning Artemis and the home servers off on purpose, and starting them again.
- `pod-security-exceptions.md`: an app must deviate from the default security context.
- `postgres-dragonfly.md`: Artemis, an app onto shared Postgres or Dragonfly.
- `renovate.md`: the PR queue, or a per-app update guard.
- `scheduling.md`: Artemis packing, descheduler thresholds, cordoning a node.
- `status-page.md`: `status.dcunha.io` checks from both clusters, heartbeats, badges.
- `storage.md`: Artemis StorageClasses, the NFS media mount, orphaned PVCs.
- `t3-artemis.md`: the internal T3 pilot, build and work repos, access checks, rollout and rollback.
- `talos.md`: Artemis node configuration, schematics, extensions, upgrades.
- `terraform.md`: OpenTofu ownership boundary and the import-first rule.
- `towonel-agent.md`: publishing any public service (either domain) on `edge-gateway`.
- `towonel.md`: Frostlink towonel hub and edge, ports, grey-cloud DNS, key material.

`ls .agents/skills/` and `ls .agents/agents/` list the skills and subagents, and both clients show
their descriptions. `mise run //ai:lint-agents` checks their frontmatter, their `.claude/`
symlinks, the `@` imports and this index.

## Writing docs in this repo

- Write markdown (`README.md` files, `AGENTS.md`, `.agents/`, and the markdown that the Hermes
  pod mounts) in plain words: short sentences, short paragraphs, no jargon. Do not rewrite parts
  of a file that you did not need to change. Never change code, commands, identifiers, paths,
  quoted errors or facts to make them plainer.
- A skill `description:` in frontmatter stays on one line. It can use an em-dash, because
  `mise run //ai:lint-agents` rejects a colon followed by a space in that value.
- A doc carries a list only when `grep` or `ls` cannot recover it: an allocation, an intent, a
  rationale, or a historical correction (the Dragonfly index registry, the media port tables, app
  role columns, the hardware inventory). If a one-line command answers the question, give the
  command, not its output (for example, which apps carry a component). Dated snapshots (key
  counts, live versions) do not belong.
- Outstanding work is a Forgejo issue that the doc links to, not a TODO in the doc.
- Do not restate a rule that lives in another file. Link to it, and say which file wins.
- Give a version fact as a command, because Renovate bumps versions. For app-template:
  `grep -rh -B1 'url: oci://.*app-template' --include=helmrelease.yaml kube | grep 'tag:' | sort | uniq -c | sort -rn | head -1`.
- Manifests carry no comments. The rationale goes in a reference doc
  (`yaml-conventions.md` § No Comments in Manifests wins).

## What was deliberately removed — do not bring it back

`grep` cannot show that something is absent on purpose.

- (Artemis) Rook-Ceph, removed in `b9008ac55`. There is no `ceph-block`, no CephFS and no
  CephCluster CRD. The only StorageClasses are `miroir` (the default, 2 replicas, use this one)
  and `miroir-local` (1 replica, only for caches and staging clones). Both are RWO, and
  neither offers RWX. App data on `miroir-local` is unreplicated. Frostlink has one StorageClass,
  `openebs-zfs`, the default.
- Dedicated per-app Postgres. immich was the last one, and it moved into the shared cluster on
  2026-09-01. The silo-first policy was superseded on 2026-07-02.
- VolSync, replaced by kopiur. The `ReplicationSource` and `ReplicationDestination` CRDs no
  longer exist.
- On Frostlink, decided against or removed:
    - `flux bootstrap`. The rebuild uses helmfile, because the Forgejo repo must hold content
      before Flux can sync.
    - SSH to the node. Talos has no SSH daemon. `talosctl` over the Headscale site link is the
      only way in.
    - Open 6443/tcp and 8443/tcp. They are closed on purpose (`oci-networking.md` § Oracle Cloud
      VCN).
    - A wildcard DNS record owned by Frostlink. Every Frostlink app has its own explicit record.
    - The Cloudflare Tunnel (retired 2026-11-12). Every public record is grey and points at the
      node.
    - PROXY-protocol passthrough to Artemis. Envoy terminates TLS and reaches Artemis over the
      towonel backhaul.
    - Cilium ClusterMesh between the clusters (removed 2026-11-14). The Cilium cluster ID and
      name are leftovers.
    - Relaxing PodSecurity on `network`. towonel has its own `privileged` namespace.
- A per-cluster copy of a shared app's Kustomization, `extras/` folders and `<app>-extras` Kustomizations
  (removed 2026-11-22). A cluster list never names `kube/base/`. Only the `base` Kustomization in
  `apps/flux-system/base/ks.yaml` links a cluster to it. hk `kube-menus`
  (`scripts/check-kube-menus.py`) fails on a Kustomization name that a cluster lists twice and on a
  path outside the app's own cluster folder.
- App manifests in `kube/base/<ns>/` and `kube/clusters/<cluster>/apps/<ns>/`, and the `components/`
  folder of each cluster. Apps live in `kube/apps/` and components in `kube/components/`.
- The `overlays/` folder of each cluster and the `base` ArtifactGenerator (removed 2026-11-23).
  Two generators made artifacts with the same names and deleted each other's.
- The `kube/clusters/current/` folder (removed 2026-11-23). It existed only inside the artifacts.
  Shared paths now name real folders, with `${CLUSTER}` filled in by the `base` Kustomization.
- The audit half of `review-app` (2026-09-01). The lint always finished first and reported PASS,
  so the audit never ran. `review-app` is the lint only, and the audit is the `audit-app`
  subagent.
