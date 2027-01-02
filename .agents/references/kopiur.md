# Reference: kopiur — home-infra

This file covers backups on both clusters. It covers the kopiur operator, `ClusterRepository/garage`,
the shared component and its defaults, the mover uid, the cache budgets, how restores behave, and
the conditions that look broken but are not. It covers backup and restore only. The StorageClass and
VolumeSnapshotClass that the movers use are in `storage.md` (Artemis) and `openebs-zfs.md`
(Frostlink).

Frostlink runs the same operator, the same component and the same repository shape. Its storage
side (`openebs-zfs`, `WaitForFirstConsumer`, `restore-pvc` deleting the PVC) is in
`openebs-zfs.md` § Backups via Kopiur, and that file wins on those points.

## kopiur

VolSync is gone. `AGENTS.md` § "What was deliberately removed" is the home for that fact, and it
wins. Every backed-up app on both clusters uses kopiur against `ClusterRepository/garage`: the
bucket `${CLUSTER}-kopiur` on Garage on atlas, at `garage.dcunha.io` (`terraform.md` § Garage on
atlas). `kubectl get snapshotpolicy -A` lists the backed-up apps on each cluster.
`grep -rln 'components/kopiur$' --include=ks.yaml kube/apps` lists the files that add the
component. On Frostlink, `ks-patch-vm-single.yaml` in `kube/apps/observability/victoria/frostlink/`
adds it to vm-single, and `kube/apps/fediverse/apoci/frostlink/ks-patch.yaml` sets the apoci
schedule and staging class. The move off the old repositories is
#3994.

The old repositories, `ClusterRepository/atlas` (Artemis, NFS `atlas/Kopiur`) and
`ClusterRepository/r2` (Frostlink, Cloudflare R2), were deleted with their data on 2026-12-24
(#4006). Garage on atlas is now the only copy of every kopiur backup. There is no off-site copy.
History from before each cluster's move to Garage is gone, except what was copied in (Artemis back
to 2026-08-31, Frostlink only its 2026-10-31 snapshot per identity).

### The component

`kube/components/kopiur/` is the shared core: `SnapshotPolicy`, `SnapshotSchedule` and `Restore`,
all named `${APP}`. It is the same on both clusters, and there is no per-cluster wrapper (#3997).
An app lists `../../../../components/kopiur` from its `ks.yaml`, with one more `../` for a part folder.

The app's StatefulSet owns the PVC through a claim template with `dataSourceRef` to the `Restore`
(§ Backing up an app). Only a chart that cannot do that adds `kube/components/kopiur/pvc/`, which
makes the `${APP}` PVC and points the policy source at it. On Frostlink that is vm-single (its chart
cannot put `dataSourceRef` on its claim template). towonel has no backup at all (`towonel.md` § Why
kopiur does not back it up).

Optional add-on: `kube/components/kopiur-deep-verify/`, a monthly deep verify into a scratch PVC
sized by `KOPIUR_DEEP_VERIFY_CAPACITY` (default `5Gi`). List it with
`grep -rln components/kopiur-deep-verify kube`.

These are the defaults. No manifest states them in one place:

| Setting       | Default                                                     | Override var                                     |
| ------------- | ----------------------------------------------------------- | ------------------------------------------------ |
| Schedule      | `H * * * *` (hourly, 2m jitter)                             | `KOPIUR_SCHEDULE`                                |
| Retention     | 5 latest / 24 hourly / 30 daily / 8 weekly / 6 monthly      | `KOPIUR_KEEP_LATEST/HOURLY/DAILY/WEEKLY/MONTHLY` |
| `copyMethod`  | `Snapshot` (VolumeSnapshot clone)                           | None                                             |
| Compression   | `zstd`, with `neverCompress` for media and archive types    | None                                             |
| Claim name    | `config` (Artemis source `${KOPIUR_CLAIM}-${APP}-0`)        | `KOPIUR_CLAIM`                                   |
| Mover uid/gid | `1000` / `1000`                                             | `KOPIUR_PUID` / `KOPIUR_PGID`                    |
| PVC size      | `5Gi` (Frostlink `pvc/` only)                               | `KOPIUR_CAPACITY`                                |
| Staging class | `miroir-local` (Frostlink apps set `openebs-zfs`)           | `KOPIUR_STAGING_STORAGECLASS`                    |
| Verification  | weekly quick (`H 4 * * 0`)                                  | add `kopiur-deep-verify` for deep                |
| Preflight     | hold the mover while `repository.backendReachable` is false | None                                             |

The snapshot class is not set on either cluster. kopiur picks the driver's default class, and
`miroir` and `zfs-snapshotclass` are both marked default.

On Artemis, the size and the StorageClass of the app volume are not component settings. They live
in the `volumeClaimTemplates` entry of the app (§ Backing up an app).

The substitute var is `${APP}` on both clusters. `kube/components/postgres` also uses `${APP}` as
its default (`${PG_APP:=${APP}}`). Set `PG_APP` only when the database name differs.

Frostlink apps are moving to the same StatefulSet claim template as Artemis (#3997). gotosocial,
continuwuity and apoci are done. apoci is one `ks.yaml` on both clusters, with the identity
`apoci@fediverse:/pvc/apoci`. Its Frostlink history was renamed from `apoci-data` with
`kopia snapshot move-history` on 2026-12-24.

Both the `SnapshotPolicy` and the `Restore` set `credentialProjection.enabled: true`, and `garage`
sets `credentialProjection.allowed: true`. The mover reads the repository Secret
`kopiur-system/kopiur-garage-secret` through projection, so no app namespace holds a copy. The old
per-namespace `components/kopiur/secret` is gone (2026-12-23).

The kopia source identity is `<policy>@<namespace>:/pvc/<name>`. The `identityDefaults` on
`garage` are `usernameExpr: policyName` and `hostnameExpr: namespace`, on both clusters. Frostlink
used `namespace + '-' + policyName` on `r2`, and its history was renamed with
`kopia snapshot move-history` in the Garage copy. If you rename a policy, kopia starts a new snapshot
lineage. The old lineage becomes an orphan, and nothing prunes it. The webhook refuses an edit that
changes the identity of a policy that already has snapshots, until the `SnapshotPolicy` carries the
annotation `kopiur.home-operations.com/allow-identity-change` (any non-empty value).

### The garage repository

`kube/apps/kopiur-system/kopiur/base/garage/` holds `ClusterRepository/garage` and the
`kopiur-garage` ExternalSecret. The ExternalSecret builds `kopiur-garage-secret` from the
1Password item `kopiur-${CLUSTER}` (`kopiur-artemis` in vault `artemis`, `kopiur-frostlink` in vault
`frostlink`). The Artemis item was named `kopiur` until 2026-12-24. It maps `GARAGE_ACCESS_KEY_ID` and
`GARAGE_SECRET_ACCESS_KEY` to `AWS_*`, and keeps `KOPIA_PASSWORD`. The password is the same one the
old repositories used, because `sync-to` keeps the source format and password.
`openebs-zfs.md` § The R2 credential key is unrecoverable if repointed applies to this password
too.

Settings that are on purpose:

- `create.enabled: false`. The repositories were created by copying (`kopia repository sync-to`),
  and `sync-to` refuses a destination that already holds a repository ("destination repository
  contains incompatible data"). A repository that kopiur could create would block a future copy
  into a wiped bucket.
- `catalog.adoption: Ignore` (§ Catalog adoption pruned Frostlink's copied history).
- `parameters.epoch.minDuration: 6h` and `health.indexBlobWarnThreshold: 4000` (§ `IndexBlobHealth`).
- The maintenance owner is `kopiur@kopiur-clusterrepository-garage`. A manual kopia client that
  runs `kopia maintenance` takes the owner. Set it back with
  `kopia maintenance set --owner=kopiur@kopiur-clusterrepository-garage`, because kopiur does not take
  over a lease that another owner holds.
- `BackendTrafficPolicy/edge` (`kube/apps/network/envoy-gateway/artemis/envoy.yaml`)
  limits each source IP on every `edge-gateway` route, `garage.dcunha.io` included. All of
  Frostlink arrives from one IP, so a large Frostlink copy or maintenance is the one most likely to
  hit it.

### A fresh bucket (Garage rebuilt or wiped)

The bucket and key are made by hand (`terraform.md` § Garage on atlas). With an empty bucket,
`garage` stays `RepositoryNotInitialized`: every backup stops and every restore retries forever.
To start one from nothing (this loses all history in that bucket):

1. Make the bucket and key, allowed only on that bucket:
   `garage bucket create <cluster>-kopiur`, `garage key create <cluster>-kopiur`,
   `garage bucket allow --read --write --owner <cluster>-kopiur --key <cluster>-kopiur`
   (each through `ssh root@10.10.99.100 docker exec ix-garage-garage-1 /garage`).
2. Put the key ID and secret in `GARAGE_ACCESS_KEY_ID` and `GARAGE_SECRET_ACCESS_KEY` of the
   1Password item `kopiur-<cluster>`. Keep `KOPIA_PASSWORD`: a new one cannot read any copy of the
   old repository. Force-sync `kopiur-system/kopiur-garage`.
3. Set `create.enabled: true` in `kube/apps/kopiur-system/kopiur/base/garage/clusterrepository.yaml`,
   test it on that cluster until `garage` is `Ready`, then set it back to `false` (the reason is
   the first bullet of § The garage repository). The other cluster's bucket already holds a
   repository, so the change is harmless there.

If the old data still exists somewhere (another bucket, an off-site copy), copy it in with
`kopia repository sync-to` instead and keep `create.enabled: false`.

### A suspended repository still loses snapshots

`spec.suspend: true` pauses new backups, maintenance and verification. It does not stop deletes.
A `Snapshot` CR made against the old repository still counts toward its policy's GFS retention after
the policy moves to a new repository. When it rolls off, kopiur runs a `snapdel-<repo>` Job against
the suspended repository and deletes the real kopia snapshot. That ran hourly against the old
repositories until the CRs were patched (#3994).

To keep a retired repository's history, set its `Snapshot` CRs to Retain before you move the
policies:

```bash
kubectl get snapshot -A -o json \
  | jq -r '.items[] | select(.status.resolved.repository.name=="<repo>") | "\(.metadata.namespace) \(.metadata.name)"' \
  | while read -r ns name; do kubectl patch snapshot -n "$ns" "$name" --type merge -p '{"spec":{"deletionPolicy":"Retain"}}'; done
```

Retention still drops the CRs, but the kopia snapshots stay.

### Catalog adoption pruned Frostlink's copied history

With `catalog.adoption` unset, kopiur adopts every discovered snapshot whose identity matches a live
`SnapshotPolicy`. It makes a `<policy>-adopted-*` `Snapshot` CR, and GFS retention then governs it.
For history copied in with `sync-to`, that went wrong. On 2026-12-23, within minutes of each
Frostlink policy switching to `garage`, retention pruned almost all the adopted copies and deleted
the real kopia snapshots. The Garage repo went from 167 snapshots to 26. Each identity kept only
the oldest copied snapshot (2026-10-31) and the new ones.

The full history was in the `r2` repository, which was deleted on 2026-12-24 (#4006). It is gone.

Artemis was not hit. Its catalog is `Capped` at 10 per identity (`catalog.retain`), its policies
moved before the scan adopted anything, and `adoption: Ignore` landed in `4cd0a26ad` before it did.
Artemis Garage history (back to 2026-08-31) has no `Snapshot` CR, so no policy prunes it. It ages
out only by hand. The `garage-disc-*` CRs on Artemis (`kubectl get snapshot -A | grep -c garage-disc`)
are discovered rows with `deletionPolicy: Retain`. Deleting them does not touch the repository.

Do not set `adoption: Adopt` on `garage`.

### Retiring an app does not purge its backups

If you delete the Flux Kustomization of an app, the kopia lineage of the app becomes an orphan.
The lineage is not deleted. Pruning the `SnapshotPolicy` or `SnapshotSchedule` does cascade to the
child `Snapshot` CRs through ownerReference GC. They vanish from `kubectl get`, and it looks done.
It is not done. The controller runs that cascade as `plan=RetainSnapshotOnScheduleDelete` or
`RetainSnapshotOnPolicyDelete` (`mode=Retain`). The snapshots stay in the repository, with no
policy left to prune them.

To purge, delete the `Snapshot` CRs explicitly. Do this before you delete the Kustomization:

```bash
kubectl delete snapshots.kopiur.home-operations.com -n <ns> -l kopiur.home-operations.com/config=<app>
```

That path honours `spec.deletionPolicy: Delete` and the
`kopiur.home-operations.com/snapshot-cleanup` finalizer. The finalizer queues the repo-side
`SnapshotDeleteBatch` job. The `MassDeletionHeld` breaker on `ClusterRepository/garage` trips above
10 pending external destructive deletions. So you must delete a long lineage in batches.

If a `Snapshot` CR stays in deletion, run
`mise run --yes //kube/clusters/artemis:release-snapshot <ns> <snapshot>`. It removes the
finalizer. The data of that snapshot stays in the repository.

The order is the whole trick, and you cannot recover from a wrong order. After the CRs are gone,
you cannot re-attach the snapshots. The `Snapshot` CRD builds a new snapshot from a PVC source. It
has no adopt or import field. The only remaining route is a manual kopia client against the
repository. The team learned this when it retired `home-automation/node-red` on 2026-09-08. It left
the 56 snapshots of that app behind on purpose, rather than purge them by hand.

`status.storageStats.snapshotCount` on the ClusterRepository is not a way to make sure that any of
this worked. `status.catalog.lastRefreshAt` lags by up to `catalog.refreshInterval` (1h), so the
number stays stale for an hour. Read the `kopiur-controller` logs instead.

### Backing up an app

An app that kopiur backs up runs as a StatefulSet. Its `volumeClaimTemplates` entry restores from
kopiur when the claim is created. This is the pattern of szinn/k8s-homelab and
onedr0p/home-ops. `kube/apps/media/thelounge/` is a small example. The exception is `cortex/t3-artemis`: its PVC comes from the HelmRelease, so its `app/kustomization.yaml` patches the policy source and removes the `Restore`.

- In the `ks.yaml`, add `../../../../components/kopiur` to the components, with one more `../` for a part folder.
- In the HelmRelease, set the controller to `type: statefulset` with
  `statefulset.podManagementPolicy: Parallel`. Add a `volumeClaimTemplates` entry with `size`,
  `storageClass: miroir` (`openebs-zfs` on Frostlink) and a `dataSourceRef` of `apiGroup: kopiur.home-operations.com`,
  `kind: Restore`, `name: "{{ .Release.Name }}"`. The size and the StorageClass live there.
  `KOPIUR_CAPACITY`, `KOPIUR_STORAGECLASS` and `KOPIUR_ACCESSMODES` do not exist.
- Name the workload `${APP}`. The `SnapshotPolicy` backs up
  `${KOPIUR_CLAIM:=config}-${APP}-0` with `sourcePathOverride: /pvc/${APP}`, so the old kopia
  history stays. A multi-controller app sets `forceRename: <app>` on the controller that owns the
  claim (`sparkyfitness`).
- The claim template is named `config` by default. If the app already has a persistence key with
  that name, such as a secret or a ConfigMap, name the template `data` and set `KOPIUR_CLAIM: data`
  in the postBuild substitute. If you do not, the template silently replaces that volume. apoci
  lost its config file this way. `cortex/cliproxyapi` uses `data`.
- A template with no mounts mounts at `/<name>` in every container. To mount it elsewhere, use
  `advancedMounts` on the template. It is keyed by the container name directly, with no controller
  level.
- A zeroscaler app adds `CONTROLLER: StatefulSet` to the postBuild substitute.
- A large restore needs `timeout: 30m` on the HelmRelease. The Helm default of 5m times out and
  rolls the release back. apoci has 5.5 GB.
- Mover uid: it defaults to 1000. Override it with `KOPIUR_PUID` and `KOPIUR_PGID` only when
  something else owns the on-disk data of the app. Read the actual ownership. Never trust the
  `fsGroup` of the pod, because it misleads. apoci reported 999, but its data was 1000. With `copyMethod: Snapshot`, the source clone is mounted
  read-only, so the kubelet cannot chgrp it. A mismatched mover gets permission denied. The
  `fsGroup` of the mover also owns the cache PVC, and the mover must be able to write to it. To
  list the apps that override the uid, run `grep -rn KOPIUR_PUID kube`.
- `restore.yaml` must mirror the mover identity of the SnapshotPolicy. If it does not, a restore
  writes files as 1000 whatever the uid of the app is, and the app cannot open its own data.
- A `Restore` is one-shot and terminal by design. Upstream says: _"a Restore is one-shot — fix the
  cause and create a new Restore"_. If you edit a completed one, it sits at
  `generation != observedGeneration` forever. kstatus then reports InProgress, and any
  `wait: true` Kustomization hangs for the full timeout in every cycle.
- The interface is delete-and-recreate, not edit. When the rendered spec of a Restore changes
  (`KOPIUR_PUID`/`KOPIUR_PGID`, storageclass, anything), delete the CR and let Flux recreate it.
  If you recreate a populator Restore over a bound PVC, nothing happens. This is documented. The
  Restore completes as `Ready=True reason=TargetAlreadyBound` with no mover run, and the live
  volume does not change. The CR has no finalizers and no ownerReferences, so deleting one cannot
  cascade.
- Do not recreate a Restore to pick up a newer snapshot on a bound PVC. It does not work. A
  populator gives a volume only to an _unbound_ claim. The source snapshot is pinned to
  `status.resolved` at first resolution. To re-restore, delete the PVC of the StatefulSet
  (`<claim>-<app>-0`) and its pod. The StatefulSet creates the claim again from its template. To re-resolve to a newer snapshot, delete and re-create the `Restore`.
- `restore.yaml` carries no `kustomize.toolkit.fluxcd.io/ssa: ignore`. Do not re-add it. Flux
  skips such objects entirely, so Flux never creates a Restore that carries it. `restore.yaml`
  keeps `mover.cache.mode: Ephemeral` and the mover identity block. Every app that overrides the
  uid depends on that block.
- `mise run //kube/clusters/artemis:apply-ks` overwrites a hand-created `Restore` with the rendered
  one. For any cross-policy restore (a rename, or recovering the data of one app into another app),
  set `onMissingSnapshot: Fail`. Then a bad source resolution fails loudly. It does not silently
  bind an empty volume. The default is `Continue`. Create both the `Restore` and the PVC by hand.
  Do not let `apply-ks` create the claim.

### Changing the component under a live app

Every `Restore` render change needs the completed `Restore` deleted while the Kustomization is
suspended, then applied. The recreated one reports `TargetAlreadyBound`. PVC specs and StatefulSet
claim templates must not change.

Do not rename or move a component folder in the same commit that repoints the apps, when a parent
Kustomization patches `spec.components` into a child (the
Frostlink `ks-patch-vm-single.yaml` does this for vm-single). The child can reconcile the new
artifact before the parent re-patches it, render with a path that no longer exists, and
garbage-collect its PVC. On 2026-12-23 this left `fediverse/apoci-data` on Frostlink
`Terminating`, held only by the running pod. It was recovered by setting the PV to `Retain`,
scaling to 0, clearing the PV `claimRef` and binding a new PVC by `volumeName`. Flux then could not
remove `spec.volumeName` (immutable), so that one field is owned by field manager
`pv-rebind-3994`. Add the new path first and remove the old one in a later commit, and set the PVs
to `Retain` before such a change.

### Moving an existing app onto the StatefulSet

Use this procedure for an app that still has a standalone `<app>` PVC and an old `Restore`.
Suspend the root Kustomization and the app Kustomization first. This is an exception to
`AGENTS.md` rule 1.

1. Scale the app to 0 (`scale-workload` in `tooling.md` § mise tasks).
2. Run `snapshot-pvc` and make sure that the snapshot is `Succeeded`.
3. Run `kubectl delete restore <app> -n <ns>`. A completed `Restore` stays pinned to its old
   snapshot, so the new claim would restore stale data.
4. If a StatefulSet named `<app>` already exists, run
   `kubectl delete sts <app> -n <ns> --cascade=orphan`. The claim templates of a StatefulSet are
   immutable.
5. Run `apply-ks` and watch the restore.

A restore mover sometimes hangs right after the log line "loaded work spec". Delete the populate
Job, not the `Restore`. The populator then starts a fresh one. Flux keeps the old `<app>` PVC,
because it has `prune: disabled`. Delete it by hand, with the user's approval, after the app works on
the new claim.

### The kopia web UI is deliberately removed (2026-08-09)

No ClusterRepository sets `spec.server`. The standalone `httproute.yaml` for
`kopiur.dcunha.io` is deleted. Do not re-add it as a "missing" route. The operator creates the
Service from `spec.server`, so the route exists only when the UI does.

The user asked for the removal, because almost nobody used the UI. The server pod also holds the
repository decryption key, even in `readOnly: true` mode.

To inspect the repository without the UI, use `kopiur status -n <ns>` and `kopiur doctor -n <ns>`.

### Mover cache budgets — `contentCacheSizeMb` / `metadataCacheSizeMb` are mandatory

Set them on the ClusterRepository. If they are not set, the maintenance mover fills its cache
PVC, and every run fails with `no space left on device`.

The kopia defaults are 5000 MB content plus 5000 MB metadata. So a 5Gi cache PVC cannot hold even
the content cache alone. These sizes were observed on the full 5Gi `kopiur-cache-atlas`:

- `cache/contents`: 4.0G
- `logs/`: 359M. Of that, `content-logs` is 346M. It is also unbounded, and kopiur has no
  configuration for log retention.
- `cache/metadata`: 295M
- `cache/index-blobs`: 170M

The connect then fails when it writes `repository.config`, and the error that surfaces is
misleading. `Cannot determine current user: user: Current requires cgo or $USER set in environment`
appears _above_ the real cause in the mover log. Read past it to the `no space left on device`
lines.

The budgets must leave headroom for logs on top of the two caches:

| Scope                     | mode         | capacity        | content | metadata | headroom |
| ------------------------- | ------------ | --------------- | ------- | -------- | -------- |
| `moverDefaults.cache`     | `Ephemeral`  | none (emptyDir) | 2000 MB | 1000 MB  | node     |
| `maintenance.mover.cache` | `Persistent` | 10Gi            | 3000 MB | 4000 MB  | ~3.5Gi   |

The per-app mover cache is an `emptyDir`, not a PVC (2026-09-07). An `Ephemeral` cache with no
`capacity` is a node-local `emptyDir`. `capacity` is the only thing that makes kopiur provision a
claim. So the `SnapshotPolicy` in the component has no `mover.cache` block. It inherits
`moverDefaults`: the mode, the budgets, and no capacity. This stops one `miroir-local` volume per
run across every hourly policy. `restore.yaml` keeps only `mover.cache.mode: Ephemeral`, with no
capacity.

A per-recipe `mover.cache` silently defeats the repository default. `MoverSpec` overlays
`MoverDefaults` field by field, and the recipe wins. The team once removed `capacity` from
`moverDefaults` alone. Nothing changed, because the component still set `capacity: 5Gi`, and the
cache PVCs kept being created. Change both, or change the component.

`storageClassName` on a cache with no `capacity` has no effect, because there is no PVC to place.
For that reason, the component has no cache storage-class variable.

Maintenance gets its own larger override. Full maintenance compacts index blobs and is bound by
metadata. It is the only kopiur cache that survives between runs, so it is the only cache that can
fill.

An ephemeral cache is regenerable, and kopiur discards it every run anyway. It is equally safe to
clear the persistent maintenance cache. Delete `kopiur-system/kopiur-cache-garage` and let kopiur
recreate it.

### Mover placement is the scheduler's job, not kopiur's (2026-09-07)

`miroir-local` is `replicas: 1` on the `nvme` pool. That pool exists only on the three control
planes. Nothing told the scheduler this. Before the fix, the scheduler placed a mover on a worker.
miroir then placed the staged PVC elsewhere in the pool. The pod never bound, because the node
affinity of a PV is immutable. The team saw this on `matter-server-20260907054400`. Both PVCs were
annotated `selected-node: talos-w-01`, with the PVs on `talos-cp-03` and `talos-cp-01`.

The fix is `storageCapacity.enabled: true` on the miroir chart, not a kopiur nodeSelector. When the
chart publishes `CSIStorageCapacity`, the scheduler treats a `(node, class)` pair with no capacity
as unfit. `miroir-local` shows 0 on the workers and a non-zero capacity on the three storage nodes
(`kubectl get csistoragecapacities -n miroir-system -o custom-columns=CLASS:.storageClassName,CAPACITY:.capacity,NODE:.nodeTopology.matchLabels`).
`miroir` (replicated, remotely consumable) stays available everywhere. The fix
constrains only the pods that actually claim from such a class.

The team tried `moverDefaults.nodeSelector` first and reverted it, for three reasons:

- It applies to the whole repository.
- `SnapshotPolicy.spec.mover` has no scheduling fields to override it per app.
- It also pins a `copyMethod: Direct` mover away from the workload that the mover must run beside.

Cost: after an agent restart, a `WaitForFirstConsumer` pod waits up to `agent.poolStatsInterval`
(60s) for fresh capacity stats before it can schedule.

### `copyMethod: Direct` was evaluated and rejected

Direct mounts the live PVC, with no VolumeSnapshot and no staged PVC. Do not propose it again.

- The churn that it removes is cheap. A `replicas: 1` miroir volume has no DRBD layer. It is a
  plain lvmthin volume, and staging already moved to `miroir-local`.
- Direct is a crash-consistent live read. It reads a database file and its `-wal` moments apart.
  Many backed-up PVCs hold a database, and several are in WAL mode (`komga`, `qbittorrent`,
  `seerr`, `rensaio`). A connection to Postgres does not mean that the
  PVC has no secondary database.
- Scanning trap: `find -printf` is GNU-only, and busybox exits silently, which reads as clean.
  `find / -xdev` never enters a PVC. Derive the mountPath from the pod spec and scan that path.

### `IndexBlobHealth: False` is a warning about index size, not a broken repository

The repository sets `spec.health.indexBlobWarnThreshold: 4000` (the default is 1000). This keeps
`IndexBlobHealth` at `Healthy`. If it flips to `False / TooManyIndexBlobs` while `Ready=True`,
backups are not failing. Read `SnapshotPolicy.status.lastSuccessfulSnapshot`. That is the signal
that matters.

Frostlink's Garage repo started above kopia's 1000 index-blob warning, carried over from the old R2 repo. Watch
it, and do not raise its threshold to hide it.

Mechanism: kopia compacts index blobs only two epochs behind the current one. An epoch cannot close
before `spec.parameters.epoch.minDuration` (`6h` here, and the kopia default is 24h). If the count
really climbs, do these steps in order:

1. Make sure that the maintenance Job runs.
2. If the Job is stuck on a stale lease owner, set `spec.maintenance.takeoverPolicy: Force` once.
3. Lower `epoch.minDuration` further.

Raising the threshold only silences the signal.

`toggle-kopiur` pauses the controller, not everything in kopiur. It leaves two things alone on
purpose:

- `kopiur-webhook`. Its Validating/MutatingWebhookConfiguration stays registered. If you scale the
  webhook to 0, every kopiur CR write fails.
- The `kopiur-garage` Kustomization. It keeps reconciling its ClusterRepository on its own 1h
  interval. Its `dependsOn: [kopiur]` is for apply order only, so suspending the parent does
  not suspend the child. It is harmless to reconcile that configuration while the controller is at
  0 replicas.

The mise tasks for snapshots and PVCs are in `tooling.md` § mise tasks, which wins. These are the
commands that it does not list:

```bash
mise run //kube/clusters/artemis:toggle-kopiur <suspend|resume>   # suspend/resume the controller (webhook stays up)
mise run --yes //kube/clusters/artemis:restore-pvc <ns> <app> [offset]  # in-place restore into a BOUND pvc; scales app to 0
kopiur status -n <ns>                      # repositories, policies, schedules
kopiur doctor -n <ns>                      # diagnose an installation
```
