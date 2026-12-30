# Reference: Shared Postgres + Dragonfly — home-infra

The cluster has one shared CNPG Postgres cluster and one shared Dragonfly. Both are in the
`database` namespace. They are the default data layer for new apps. See
`.agents/instructions/cluster-conventions.md` § Deployment Philosophy.

Shared Postgres cluster: every app that carries `kube/components/postgres`, with `APP` set in the
`postBuild` of its `ks.yaml`, is on it. This file has no roster on purpose, because the roster
changes with every onboarding. Run `grep -rln 'components/postgres' kube/clusters/artemis/apps/ kube/base/`
for the tree. Run `kubectl get database -n database --context artemis` for what actually reconciled.

Shared Dragonfly: the index table further down is the authoritative list of which app uses which
index.

Each further app migration is its own session. Use this doc when you do one.

## What's live

- Cluster: `postgres-19` in `database`. It has `instances: 2` (HA, `primaryUpdateMethod: switchover`).
  The name carries the major version. The next major upgrade creates a new cluster, `postgres-20`.
  It imports the data with `bootstrap.initdb.import` of type `monolith`. Then you point the apps at
  it and remove the old cluster. Do not change the image of `postgres-19` to another major version.
  Both instances run on nodes in zone `pantheon` (VMs on one Proxmox host), so a pantheon outage
  takes both down. The barman archive on atlas, and its R2 mirror, are the copies that survive that. The image comes from the `home-operations-minimal-trixie`
  `ClusterImageCatalog` (§ The image catalog). Renovate moves it, so do not trust a version written here. On both clusters, the base Cluster opts in to the catalog's pgvector and VectorChord entries through
  `postgresql.extensions`, so vector-search apps do not need a separate cluster fork. Here an image
  bump is a switchover. Clients see a short break in the connection, not an outage. Frostlink also
  runs two instances, on its one node, with the same direct connection. `database.md` wins for Frostlink.
- No pooler. Apps connect straight to `postgres-19-rw` with a password over TLS. Do not add a
  pgbouncer back unless you can point at a measured problem with the connection count. The old
  `poolMode: session` pooler gave no multiplexing. Its `pg_ident` map also let the pooler cert
  authenticate as any role.
- Dragonfly: `dragonfly` in `database`. It has 2 replicas (master and replica, with failover
  that the operator manages). It runs with
  `--cluster_mode=emulated --lock_on_hashtags --default_lua_flags=allow-undeclared-keys` so that
  most clients work with it. It has no auth and no persistence. For consumers, see the index table
  below.
- Backups: barman-cloud → Garage on atlas (`s3://artemis-barman/` at `https://garage.dcunha.io`,
  folder `pg19`), with a daily schedule and on-demand `Backup` CRs (§ Backups to Garage). Restores
  from both copies worked live on 2026-12-22 (§ Restore test).
- CA chain (both clusters): the `postgres-server-ca` and `postgres-client-ca` ClusterIssuers in
  `cert-manager` (`kube/base/cert-manager/postgres-ca/`). The shared trust-manager Bundle
  `postgres-server-trust` copies the public server CA into a Secret of that name in every
  namespace, and apps mount it. CNPG reads the CAs from the `ca.crt` of its own cert-manager
  Secrets (`postgres-19-server-cert`, `postgres-replication-cert`), not from a Bundle. Never
  reflect the raw CA secrets (see Gotchas). `database.md` wins for Frostlink.

## Where the server manifests live

Both clusters share one server definition in `kube/base/database/postgres/` (issue
[#3968](https://git.dcunha.io/Exikle/home-infra/issues/3968)). The Postgres image and the extension images come
from the `home-operations-minimal-trixie` `ClusterImageCatalog` (§ The image catalog). Each
cluster's `kube/clusters/<cluster>/apps/database/postgres/cluster/kustomization.yaml` patches in
what differs: size, storage class, `pg_hba`, the server cert and, on Frostlink, the
pooler. The extensions (pgvector, vchord) are in the base, so both clusters load them. Both clusters are named `postgres-19`.

The base sets `postgresql.synchronous: {method: any, number: 1, dataDurability: preferred}`. A
commit waits for one replica while one is healthy, and falls back to async when none is, so a
replica outage never blocks writes. Changing it is a reload, not a restart.

The Cluster CR carries `kustomize.toolkit.fluxcd.io/prune: disabled`. No Flux change, rename or
deleted `ks.yaml` can garbage-collect the database. To remove a Cluster, delete it by hand.

Barman archives to `serverName: pg19` on both clusters, one folder per major version, because
`pg_upgrade` and a new cluster both restart the timeline. The next major gets `pg20`.

### Restore by default

The Cluster bootstraps with `bootstrap.recovery` from its own `garage-store` archive (`externalClusters`
entry `postgres-backup`). CNPG reads `bootstrap` only when it creates a cluster, so this does
nothing to a running one. A rebuilt cluster restores instead of starting empty. The
`cnpg.io/skipEmptyWalArchiveCheck` annotation lets the restored cluster archive into the folder it
came from.

Keep the empty `app` database and its owner role; a restore creates both if they are missing. CNPG
runs its default metric queries there as `cnpg_metrics_exporter`. If `CNPGMetricsMissing` fires,
check that `app` exists and that `cnpg_metrics_exporter` has `CONNECT` on it.

A brand-new cluster with no backup yet adds the component
`kube/base/database/postgres/initdb` to its `kustomization.yaml`. It switches to `initdb` and removes
the annotation. Its `PostgresInitdbBootstrap` alert fires once a base backup exists. Then remove the
component, or a later rebuild starts empty.

CNPG writes `bootstrap.initdb` into the spec at creation, and Flux does not own that field. Applying
`recovery` over it then fails with `spec.bootstrap: Forbidden: Only one bootstrap method can be
specified at a time`. The live clusters were switched once with a JSON-patch `replace` of
`/spec/bootstrap` under `--field-manager=kustomize-controller` (2026-12-21). Do the same on any
cluster that was created with `initdb`.

## Onboarding an app onto shared Postgres

One component, `kube/components/postgres/`, serves every app. It replaced the Artemis
`components/postgres/app` + `tenants` pair and the shared `postgres-artemis` password in issue
[#3968](https://git.dcunha.io/Exikle/home-infra/issues/3968) Phase 2, and Frostlink's cert-based
pooler components in Phase 3.

1. Wire the `ks.yaml` of the app:

    ```yaml
    components:
        - ../../../../../../components/postgres
    postBuild:
        substitute:
            APP: *app
    ```

    The path climbs to `kube/components/`, the same depth as `components/alerts`. Every app must
    set `APP`, because Flux envsubst is strict and evaluates both halves of `${PG_APP:=${APP}}`.

    Optional substitutions:

    | Variable              | Default          | Use                                                           |
    | --------------------- | ---------------- | ------------------------------------------------------------- |
    | `PG_APP`              | `${APP}`         | The database name, when it differs from the app name          |
    | `DATABASE_OWNER`      | `${PG_APP}`      | The role name, when it differs from the database name         |
    | `POSTGRES_SERVICE`    | `postgres-19-rw` | The host Service                                              |
    | `POSTGRES_EXTENSIONS` | (none)           | Extensions on the `Database`, `;`-separated (`vector;vchord`) |

2. The namespace `kustomization.yaml` carries `../../../../components/postgres/roles` in its
   `components`. It adds the `postgres-roles` ResourceSet to that namespace.

3. In the namespace of the app the component creates:

    - A `Password` generator `<app>-postgres` (64 characters, no symbols).
    - An `<app>-postgres` ExternalSecret that generates the password once
      (`refreshPolicy: CreatedOnce`) and builds the Secret `<app>-postgres`. Nothing stores the
      password outside the cluster. A rebuild generates a new one and CNPG sets it on the role.
    - A `ResourceSetInputProvider` `<app>-postgres` labelled `postgres.dcunha.io/role: "true"`.
    - An `<app>-postgres` ConfigMap with the libpq SSL env (`PGSSLMODE`, `PGSSLROOTCERT`).

    The `postgres-roles` ResourceSet reads every provider in its namespace and creates in
    `database`:

    - A Secret `postgres-<owner>-auth`, copied from `<app>-postgres`
      (`fluxcd.controlplane.io/copyFrom`). The source Secret carries
      `reconcile.fluxcd.io/watch: Enabled`, so a change reaches the copy at once.
    - `DatabaseRole/postgres-<owner>` with `password.mode: secret` reading that copy, `retain`.
    - `Database/postgres-<db>`, `retain`, with the extensions from `POSTGRES_EXTENSIONS`. vchord
      gets its pinned version in `kube/components/postgres/roles/resourceset.yaml`.

    Underscores in the owner become dashes in object names (`kritika_app` →
    `postgres-kritika-app`). A provider without `database` creates only the role.

    Connect with the Secret, not the ConfigMap. Pick the DSN key by driver:

    | Key          | For                       | Shape                                                                        |
    | ------------ | ------------------------- | ---------------------------------------------------------------------------- |
    | `url`        | libpq, pgx, node-postgres | `?sslmode=verify-full&sslrootcert=<CA path>`                                 |
    | `url_node`   | postgres-js               | `?sslmode=verify-full` only. The CA comes from `NODE_EXTRA_CA_CERTS`         |
    | `url_prisma` | Prisma                    | `?sslmode=verify-full&sslcert=<CA path>`. Here `sslcert` means the root cert |

    `mise run //kube/clusters/artemis:check-postgres <ns> <app>` tests only the `url` key, on
    purpose. psql is libpq. It reads the Prisma `sslcert=` as a _client_ cert, and it has no CA for
    the postgres-js shape. All three keys carry the same credentials, so the check still proves
    the credential, the CA and `verify-full`. It cannot prove that the app uses the right key.

    A wrong key is a hard failure. postgres-js sends unknown connection-string parameters to the
    server as startup parameters, so a libpq-shaped DSN gets
    `unrecognized configuration parameter "sslrootcert"`. This caused an outage of streamystats.
    Prisma silently drops what it does not recognise, so a wrong DSN there fails _open_.

    The Secret also holds discrete fields (`POSTGRES_HOST`/`PORT`/`DATABASE`/`USERNAME`/`PASSWORD`).

    Never delete the `<app>-postgres` Secret. The ExternalSecret generates a new password and the
    role follows, but pods keep the old one until they restart.

4. The pod does not start until Postgres is ready. The component adds `ksgate` scheduling gates to
   every HelmRelease without `postgres.dcunha.io/skip-patch`: the Cluster has a ready instance, the
   Service exists, and `Database/postgres-<db>` reports `status.applied: true`. A
   `SchedulingGated` pod during that wait is expected.

5. Password changes need a pod restart. Reloader does not see a recreated Secret (only an update
   to one), and apoci and grafana have no reloader annotation. Restart the app by hand after a new
   password.

6. Some apps keep the DSN in a config file on their PVC. That wiring is not in git. For example,
   `recorder.db_url` of Home Assistant lives in `/config/configuration.yaml` on the PVC. Inject
   the DSN as an env var from the component Secret, reference the env var from the config file
   (HA: `db_url: !env_var RECORDER_DB_URL`) so that the credential never lands on disk, and keep a
   backup of the pre-migration config beside it. A PVC restore from before the migration silently
   points the app back at its old database.

### Roles: what to know about `DatabaseRole`

- It adopts, and adoption is destructive to omitted attributes. Pointing a `DatabaseRole` at an
  existing role rewrites _every_ attribute to match the manifest, revokes memberships that are not
  in `inRoles`, resets an omitted `connectionLimit` to `-1` and an omitted `validUntil` to
  `infinity`. If a role needs `inRoles` or a connection limit, write it into the manifest.
- `databaseRoleReclaimPolicy: retain` (and `databaseReclaimPolicy: retain` on the `Database`) is
  written out and must stay. Deleting the `ks.yaml` of an app deletes the CRs; under `retain` the
  role, the database and its data stay. The Phase 2 cutover deleted every old `<app>-19` CR and
  recreated them as `postgres-<app>` with no data loss because of this.
- It does not repair drift. CNPG reconciles a `DatabaseRole` when its spec or its password Secret
  changes, not when someone runs `ALTER ROLE` by hand.
- CNPG reads the password Secret with the Cluster's own service account. If a `DatabaseRole`
  reports `secrets "postgres-<owner>-auth" is forbidden`, the role was created before CNPG had
  added that Secret to the Cluster's RBAC; it clears on the next Cluster reconcile
  (`kubectl annotate cluster postgres-19 -n database cnpg.io/reconciliationLoop=$(date +%s) --overwrite`).
- A role cannot go back from `password.mode: secret`/`generate` to a plain password field.

Extra roles live beside the app with the same pieces: a `Password` generator (or the component's),
an ExternalSecret with `refreshPolicy: CreatedOnce`, and a `ResourceSetInputProvider` with
`owner` and `secret`. `kritika` and `kritika_app` (`kube/clusters/artemis/apps/kritika/kritika/app/`)
and `sparkyfitness-app` (`kube/clusters/artemis/apps/default/sparkyfitness/app/`) do this.

## There are no pgbouncer sidecars

Do not add one back to solve a TLS problem. Solve it with the right DSN key from the table above.
Servarr has no `SslMode` option, but Npgsql negotiates TLS against a `hostssl` line anyway.
`pg_stat_ssl` reports `ssl=t` for the role.

Servarr logs its connection string, password included, at Info level on every startup
(`MigrationController: *** Migrating Database=...;Password=... ***`). Pod logs go to
VictoriaLogs. Each role has its own generated password, so one log line exposes only that app's
role. Remember it before you treat log access as low-sensitivity.

### CR-based apps get the Database CR, but not the pod patch

The patch in `kube/components/postgres` targets `kind: HelmRelease` only. An app that is deployed
as a custom resource still gets the Secret and the input provider, so the ResourceSet creates its
Database and role. These are plain resources, not patches. The app does not get the ksgate scheduling gates or the server-CA volume
mount.

So a CR app declares its own mount. `observability/grafana` (a `Grafana` CR) does. If an app
does not have the mount, nothing tells you: `verify-full` has no CA to check against.

A HelmRelease can also opt out of the gates and the mount. The patch skips any HelmRelease that
carries the annotation `postgres.dcunha.io/skip-patch` (`annotationSelector` in
`kube/components/postgres/kustomization.yaml`). seerr and zitadel do, and write the gates
themselves; their `database-applied` gate names `postgres-<app>`.

## Onboarding an app onto shared Dragonfly

This is a config cutover only. It needs no data migration and no kustomize component. Dragonfly is
a cache with no auth and nothing to provision per app. It also has no scheduling gate, on
purpose. Postgres is a hard dependency, because the `Database` CR and the role password of the app
must exist before the app can authenticate. A cache is a soft dependency, and Redis-protocol
clients already retry and reconnect on their own. The design follows
[mortebrume/homelab](https://github.com/mortebrume/homelab), which runs 8 apps against a shared
Dragonfly this way with no gates.

1. Claim the next unused index from the table below and add a row for the app. Index `0` is
   reserved and never assigned. A pod that did not configure an index silently uses `0`. The
   mistake is then obvious at once, and it does not collide with a real app.

    This table is an allocation registry, not a derived list. An index that is held for an app
    that has not configured it yet exists nowhere else, so `grep` cannot find it. The table does
    not record key counts, on purpose. `redis-cli INFO keyspace` (below) gives them live.

    | Index | App                                     | Where the index is set                     |
    | ----- | --------------------------------------- | ------------------------------------------ |
    | 0     | _(reserved, never assign)_              | —                                          |
    | 1     | paperless                               | `PAPERLESS_REDIS` URL suffix `/1`          |
    | 2     | immich                                  | `REDIS_DBINDEX: "2"` (app + microservices) |
    | 3     | renovate (package cache)                | `RENOVATE_REDIS_URL` suffix `/3`           |
    | 4     | _(free)_                                | —                                          |
    | 5     | trawl (Cloudflare bypass session cache) | `REDIS_URL` suffix `/5`                    |
    | 6     | silo                                    | `REDIS_URL` suffix `/6`                    |

    Index 3 was claimed by litellm, which never set it. litellm no longer exists, and Renovate took
    the index on 2026-11-21. Index 4 held tekton-runner checkpoints until 2026-10-27. tekton-runner
    no longer exists.

    Use the keyspace to make sure that an app uses its index. The manifest can be wrong, but the
    keyspace cannot:

    ```bash
    kubectl -n database exec dragonfly-0 -c dragonfly --context artemis -- redis-cli INFO keyspace
    ```

2. Point the Redis or cache env of the app directly at
   `redis://dragonfly.database.svc:6379/<index>`. If the app does not take a single URL, use its
   host, port and db-index fields.
3. Remove the old sidecar or embedded Redis or Valkey container, its config, and any PVC it had.
   Dragonfly needs none of that.
4. Add the namespace of the app to `dragonfly-clients`
   (`kube/clusters/artemis/apps/database/dragonfly/cluster/networkpolicy-clients.yaml`).

    The dragonfly-operator generates its own `dragonfly` NetworkPolicy. The Dragonfly CR owns it,
    so you cannot manage it from git. Its 6379 ingress rule is a bare `podSelector: {}`. That means
    "this namespace only", and it drops every client from another namespace. NetworkPolicies
    union, so `dragonfly-clients` is what widens it. If you skip this step, the app fails with
    connect timeouts, not refusals. The symptom does not point at a policy.

## Backups to Garage

Since 2026-12-22 (#3977), both clusters send barman to Garage on atlas, not to Cloudflare R2.
The whole cluster lives in `kube/base/database/postgres/cluster/`: the `garage-store` ObjectStore
(`s3://${CLUSTER}-barman/`), the `barman-garage` ExternalSecret and the certificates. The
ExternalSecret reads the `GARAGE_*` fields of the `barman` item. Each cluster's store reads its
own vault first, so each cluster gets its own key. The cluster folders hold only the real differences: sizing and
storage, and the Grafana dashboard on
Artemis (Frostlink has no grafana-operator). Garage itself, its buckets and keys, are in
`terraform.md` § Garage on atlas. The path to it is in `networking.md` § Garage.

- The R2 history up to the cutover was copied into the Garage buckets, so `pg19/` holds both. The
  old prefixes `postgres-19/` (Artemis) and `postgres-pg19/` (Frostlink) came along too. They
  were deleted on 2026-12-22, after the chain check and the restore tests passed. Each bucket
  now holds only `pg19/`.
- The off-site copy is the `barman-mirror` CronJob on each cluster (§ Off-site mirror to R2).
- The barman plugin's Role names the ObjectStore and its Secret. CNPG rewrites it only when it
  reconciles the Cluster. If WAL archiving fails with `cannot get resource "objectstores"` right
  after a rename, the Cluster is stuck on something else (on 2026-12-22, the server certificate),
  and the Role keeps the old name.
- The server certificate lists only the `.database.svc` and `.database.svc.cluster.local`
  names. The Artemis server CA has name constraints that do not allow the short `postgres-19-rw`
  names. CNPG then refuses the certificate and stops reconciling the Cluster.
- `CNPGBackupTooOld` warns when the newest completed base backup is more than 30 hours old, or when
  its metric is missing. It reads the barman plugin's
  `barman_cloud_cloudnative_pg_io_last_available_backup_timestamp`, which comes from the ObjectStore
  status. `cnpg_collector_last_available_backup_timestamp` is always 0 with the plugin. A new
  cluster warns until its first backup. The alert cannot tell if a backup restores.

### The `barman` 1Password item

Every backup key lives in one item, `barman`, in each cluster's own vault (2026-12-22). It
follows the repo-wide rule: one item per app, named after the app, in the cluster's vault, or in
`infrastructure` when both clusters share it.

| Fields                                                                 | Key                                                         | Read by                |
| ---------------------------------------------------------------------- | ----------------------------------------------------------- | ---------------------- |
| `GARAGE_ACCESS_KEY_ID`, `GARAGE_SECRET_ACCESS_KEY`                     | Garage `<cluster>-barman`, read and write on its bucket     | `barman-garage` (CNPG) |
| `GARAGE_MIRROR_ACCESS_KEY_ID`, `GARAGE_MIRROR_SECRET_ACCESS_KEY`       | Garage `<cluster>-barman-mirror`, read only on its bucket   | `barman-mirror`        |
| `R2_BUCKET`, `R2_ENDPOINT`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | R2 token, Object Read & Write on R2 `<cluster>-barman` only | `barman-mirror`        |

### Off-site mirror to R2

`kube/base/database/barman-mirror/` runs on each cluster daily at 02:00 local, after the 00:30
base backup. Each cluster syncs only its own backups, `garage:${CLUSTER}-barman/pg19/` to
`${CLUSTER}-barman/pg19/` in R2 (2026-12-22, #3977). R2 keeps a short window, not the
full 14 days:

- The newest 3 base backups (`KEEP_BACKUPS`), picked by name.
- All WAL from the `begin_wal` in the oldest kept backup's `backup.info`, so each kept backup can
  replay forward.
- Every `*.history` file, whatever its age. A restore past a timeline switch needs them.

It is `rclone sync --include-from ... --delete-excluded`, so anything that leaves the window is
deleted from R2. Do not replace it with an R2 lifecycle rule: an age cut ignores which base
backup the WAL depends on.

Before it syncs, the script checks that Garage holds a restorable chain. If any check fails, it
prints `CHAIN:` lines, exits 1 and does not touch R2, so R2 keeps its last good copy and
`BarmanMirrorJobFailed` fires:

- Every kept backup has `status=DONE`, and its `begin_wal` and `end_wal` segments exist.
- From the oldest kept `begin_wal` on, each timeline has no missing segment, and each new timeline
  starts where the last one ended (its `.partial` counts as the end).
- Every timeline in that range has its `<timeline>.history` file.

The script runs on busybox (the rclone image), which has no hex functions in `awk`. The WAL
position comes from shell arithmetic, `$((0x...))`.

### Fixing a CHAIN failure

Act the same day. Postgres recycles WAL segments from `pg_wal` within hours of archiving them, so
a missing segment can only come from another copy.

- A missing `.history` file is always recoverable. Postgres keeps every timeline history file in
  `pg_wal` for good, on every instance:

    ```bash
    kubectl -n database exec postgres-19-1 -c postgres --context <cluster> -- \
      cat /var/lib/postgresql/data/pgdata/pg_wal/<timeline>.history > <timeline>.history
    zstd <timeline>.history   # barman stores WAL as .zst
    ```

    Upload it to `<cluster>-barman/pg19/wals/` with the `GARAGE_*` key of the `barman` item.

- A missing segment: look in an older prefix of the same bucket, if one exists, then in the R2 copy, then in `pg_wal` on both instances. Copy it into place under the same name.
  If no copy exists, that backup cannot be restored. Take an on-demand backup (§ Orphaned
  prefixes) so a good one exists, and keep the broken one out of the count until it ages out.

On 2026-12-22 Frostlink's oldest backup was missing its first segment and two history files. The
`postgres-pg19/` to `pg19/` rename split them: one segment was archived to the old folder a minute
before the first backup in the new one began. Separately, `00000004.history` was marked archived
on the primary but never reached any bucket (cause unknown). The copies of the old folder and the
pods supplied all three. The `R2 → Garage` copy had matched file for file, which proved only that
the copy was faithful, not that the chain was whole.

- Both clusters read Garage at `https://garage.dcunha.io`, the same endpoint barman writes to.
- The keys come from the `barman` item in each cluster's own vault (§ The `barman` 1Password item):
    - `GARAGE_MIRROR_*`: the Garage key `<cluster>-barman-mirror`, with read only on
      `<cluster>-barman`. A script bug cannot delete the real backups.
    - `R2_*`: an R2 API token with Object Read & Write on the `<cluster>-barman` R2 bucket only, so
      it cannot reach kopiur's bucket or the other cluster's. The buckets and tokens were made in
      the Cloudflare dashboard. No key we hold can create R2 buckets.
- Buckets follow `<cluster>-<tool>`, one per cluster and backup tool, in both Garage and R2.
- The rclone remotes are `garage` and `r2`, set with `RCLONE_CONFIG_<NAME>_*` env vars. Those
  names cannot express a hyphen in a remote name.
- The script ConfigMap carries `kustomize.toolkit.fluxcd.io/substitute: disabled`, so Flux leaves
  the shell `${...}` in it alone. `CLUSTER` reaches the script as an env var.
- `BarmanMirrorJobFailed` and `BarmanMirrorStale` (no success in 26 h) alert on it.
- To test the script locally without writing, export `CLUSTER`, `R2_BUCKET` and the same env vars and run it
  with `RCLONE_DRY_RUN=true`.

## Backup sizing — why the WAL settings are what they are

An audit on 2026-08-05 found that WAL, not base backups, was about 73% of the `artemis-kopiur`
bucket. The whole `postgres` cluster holds only about 320 MB of actual data across all databases.
It generated about 2.2 GiB of WAL per day. That is about 7× the entire database, every day.

`pg_stat_wal` gave the cause. 942,903 full-page images made up about 90% of 7.36 GB of
`wal_bytes`. Postgres writes a full 8 KiB page image the first time a page changes after each
checkpoint. `checkpoint_timeout` was at the 5-minute default. 727 of 736 checkpoints were timed,
not caused by size. So Postgres wrote a small working set that changes all the time into WAL 288
times a day. `checkpoint_timeout: 30min` is the fix that actually reduces bytes, because it cuts
how often Postgres writes those page images again. `max_wal_size: 2GB` is headroom. It keeps the
checkpoints timed, so that they do not become size-driven at the longer interval.

The team did not enable `wal_compression`, on purpose. It compresses full-page images inside the
WAL record. But the ObjectStore already applies `wal: compression: zstd` to the whole segment, and
that gets nearly the same ratio. The segments already compressed about 5:1 (16 MiB → 2-4 MiB). If
the team turns it on, it mostly moves the compression earlier. It does not shrink what
lands in R2. Consider it again if local `pg_wal` volume or replication bandwidth becomes the
problem.

WAL now lives on its own 8Gi volume (added 2026-09-01, #1916). A stalled archive fills that volume,
not the data volume, and `CNPGWalArchiveBacklog` pages before it matters.

`archive_timeout` controls the number of objects, not the number of bytes. It forces a segment
upload even when the segment is not full. Both clusters use the CNPG default of `5min`, so the
archive is at most 5 minutes stale. That puts a floor of 288 uploads a day under each bucket,
whatever the activity. The unused tail of a force-switched segment is zero-padding that
compresses to almost nothing, so the cost is object count, not storage. Artemis ran `900s` while
the archive was on R2 and paid per operation. Garage on atlas has no per-operation cost, so the
tighter RPO won (2026-12-22). `postgres-19` runs `instances: 2` with streaming replication, so
the archive is the copy for when both nodes are lost. It is not the first line of recovery.

Retention on the `garage-store` ObjectStore is `14d` on both clusters (2026-12-22).

### Orphaned prefixes are never reclaimed by `retentionPolicy`

Barman expires only servers that it still manages. A prefix of a retired cluster therefore stays
in the bucket forever, with no ObjectStore, Cluster or repo reference that points at it. After a
major-version migration or a restore test, delete the old prefix by hand. Nothing in the cluster
does it for you.

List the prefixes against a live listing before you believe any inventory in this file:

```bash
ssh root@10.10.99.100 docker exec ix-garage-garage-1 /garage bucket info artemis-barman
```

Or list it with rclone and the `GARAGE_*` key of the `barman` item (`terraform.md` § Garage on atlas).

Garage answers a fast `rclone purge` of a few thousand objects with `429 TooManyRequests`, and
rclone gives up on the rest. Run it again with `--tpslimit 5 --transfers 2`. Live WAL archiving
went through the same endpoint during the purge on 2026-12-22 without a failure.

Before you delete an old prefix after a rename or a move, the new prefix must pass the mirror's
chain check (§ Off-site mirror to R2) and a restore test. A prefix change can leave the first
segment of the first new backup, or a timeline history file, only in the old prefix. Deleting it
then breaks that backup for good.

The gate for a purge is a backup, not a waiting period. The old prefix stops being the rollback
when the _new_ lineage holds a base backup that actually contains the app. Take an on-demand
backup. Do not wait for the nightly one:

```bash
kubectl create -f - <<'MANIFEST'   # the cnpg kubectl plugin is not installed
apiVersion: postgresql.cnpg.io/v1
kind: Backup
metadata: { name: postgres-post-<app>-migration, namespace: database }
spec:
  cluster: { name: postgres-19 }
  method: plugin
  pluginConfiguration: { name: barman-cloud.cloudnative-pg.io }
MANIFEST
```

Make sure that it landed by its size, not only by its timestamp. The post-immich backup grew from
150.6 MiB to 604.3 MiB, which matches the 527 MB database of immich. If a base backup did not
grow, it did not pick up the app.

One fact made the immich rollback worth less than it looked: a barman prefix holds only the
database. The Immich library is NFS on atlas (`/mnt/atlas/media/photos`). A restore of an old
prefix puts the metadata out of sync with the files already on disk. Before you keep a
prefix, weigh it against what it can actually restore.

### Restore test

A restore test bootstraps a throwaway one-instance Cluster from the backups and compares it with
live. Apply it by hand with `kubectl apply`, not through git, and leave `postgres-19` alone:

- `bootstrap.recovery` from an `externalClusters` entry with the plugin, `serverName: pg19`.
- No `plugins:` WAL archiver. Otherwise the scratch cluster archives into the same store.
- Same `imageCatalogRef` as live, with the `pgvector` and `vchord` extensions and
  `shared_preload_libraries`, to match the data that live holds.
- Artemis: `storageClass: miroir-local` and a `nodeSelector` on a node with free `nvme` space
  (#3979).
- From R2: a temporary Secret with the `R2_*` fields of the `barman` item (`REGION=auto`) and a
  temporary ObjectStore with `destinationPath: s3://<cluster>-barman/` and the `R2_ENDPOINT`.

Compare `count(*)` of every table in the app's database (quote the names with `quote_ident`;
the arr apps use mixed case) and the newest rows of a few real tables. Then delete the Cluster
and any temporary ObjectStore and Secret. CNPG deletes the PVC with the Cluster.

Results on 2026-12-22 (#3977):

| Cluster   | Source | Database   | Result                                                              |
| --------- | ------ | ---------- | ------------------------------------------------------------------- |
| Frostlink | R2     | gotosocial | 68 of 69 tables equal; `tombstones` short by rows written since     |
| Artemis   | Garage | sonarr     | 40 of 41 tables equal; `Commands` (a job queue) churned; ~5 min lag |

Both replayed to the newest archived WAL from the newest base backup, then opened on a new
timeline (one above live). Ready in about 2 minutes on Frostlink and 6 on Artemis. Neither test
restored from an older backup across a timeline switch.

## Dedicated CNPG clusters — there are none

A per-app `Cluster` is not the default, and has not been since 2026-07-02. The old `cnpg-database`
skill taught "one Cluster per app, never shared" with `username`/`password` ExternalSecrets. The
shared cluster above replaces that policy. The team retired the skill on 2026-08-21.

The fleet has exactly one CNPG `Cluster`. `kubectl get cluster -A --context artemis` lists it. Read
the `home-operations-minimal-trixie` `ClusterImageCatalog` for the live version, because Renovate moves it. Storage is `40Gi` data + `8Gi`
WAL, with the `garage-store` ObjectStore at `s3://artemis-barman/` on Garage (§ Backups to Garage).

### Check the shared cluster before forking one

The shared cluster loads VectorChord through `postgresql.extensions`, not through a forked base
image. So it usually already has what an app needs. One query on the primary settles it:
`SELECT name, default_version FROM pg_available_extensions`. If you must fork, follow these rules:

- Say why in the commit.
- Give the new cluster its own `walStorage`.
- Connect through `<name>-rw`.

The R2 prefix is fixed when the cluster is created. If you rename the Cluster, the whole barman
server becomes an orphan (see § Orphaned prefixes).

### What the immich migration actually took

This list is here because the next consolidation will look the same:

- Create the extensions before the restore. The component's `Database` has no `extensions` field
  (see Gotchas), so run `CREATE EXTENSION` by hand on the new database. A dump loads index
  definitions that reference extension types. Without the extensions, the restore fails midway.
- Use dump and restore, not logical replication. It rebuilds the vector indexes, which you want
  across a pgvector version change anyway.
- Make sure that the vector index works, not only the row counts. Run `EXPLAIN` on a
  nearest-neighbour query and look for an `Index Scan`, not a `Seq Scan`. VectorChord also needs
  `SET vchordrq.probes` in the session. Without it, the query stops with
  `need 1 probes, but 0 probes provided`. Immich sets that session setting itself, so the error
  does not mean a broken index.
- Raise the startup budget of the app first. A database migration is another cold start.
  Migrations can take longer than a short startup probe allows, and the pod then restart-loops.

### Retiring an app's own Postgres leaves its PVC behind

The migration off per-app databases deletes the StatefulSet, not the claim. `miroir` is
`reclaimPolicy: Delete`, but that applies only when the PVC is deleted. Nothing references an
orphaned claim. The cluster keeps it forever, it costs one copy per replica, and it looks the same
as a healthy one in `kubectl get pvc`. Delete the PVC as the last step of any migration off a
per-app database.

`storage.md` § Orphaned PVCs keeps the live orphan inventory in one place only. It also has the
pod-volume diff that finds them. The team reclaimed the seven that it missed before on 2026-09-01
under [#1889](https://git.dcunha.io/Exikle/home-infra/issues/1889).

### The PVC is one of four things a retirement leaves behind

The #1889 audit found the same shape four times. Flux prunes the declarative object, and the
object that holds the bytes stays, by design. When you retire an app from the shared cluster, look
at all four, not only the PVC:

| Left behind            | Why it stays                                                                                    |
| ---------------------- | ----------------------------------------------------------------------------------------------- |
| The PVC                | `reclaimPolicy: Delete` applies when the PVC is deleted, not when the StatefulSet is deleted    |
| The database           | `databaseReclaimPolicy: retain` is the CNPG default. The `Database` CR goes, the database stays |
| The client-cert Secret | cert-manager does not delete a Secret when its `Certificate` is pruned                          |
| The barman R2 prefix   | `retentionPolicy` only expires servers that barman still manages (see § Orphaned prefixes)      |

The trap is that `databaseReclaimPolicy: retain` is the default. Every app that you remove from the
shared cluster leaves its database behind, unless you drop it explicitly. Find the primary first,
because it moves on switchover:

```bash
kubectl get pods -n database -l cnpg.io/cluster=postgres-19,role=primary --context artemis
```

A hand-made `Backup` CR is a fifth, rarer case. A `ScheduledBackup` owns the Backups that it
creates (`backupOwnerReference: self`), so those Backups go when the ScheduledBackup goes. A
Backup that you create by hand has no owner reference, so it stays. Deleting that CR does not
touch the R2 data.

Set up a dedicated cluster only when the app cannot share. Examples are an extension that the
shared cluster does not load, a major-version pin, or a hard isolation requirement. Say why in the
commit. If you do, follow these rules:

| Rule                                | Why                                                                                                                                                                                                                        |
| ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Always give it its own `walStorage` | If WAL shares the data disk and archiving lags (or is not configured), WAL fills the data PVC and the pod goes into CrashLoopBackOff. A separate volume turns a cluster-down event into a warning about a stalled archive. |
| Connect via `<name>-rw`             | CNPG creates `<name>-rw` (read-write) and `<name>-ro` for you. `<name>` alone is not a Service.                                                                                                                            |
| Back it up with barman              | Use the barman-cloud plugin, as the shared cluster does (`plugins` in its `cluster.yaml`). The kopiur component backs up an app StatefulSet claim, not a CNPG PVC.                                                         |

### Common issues — dedicated or shared

| Symptom                          | Cause                                                                        | Fix                                                                                                                                                                                                               |
| -------------------------------- | ---------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Pod stuck `Pending`              | `miroir` PVC not bound (WaitForFirstConsumer needs a consumer)               | Look at the miroir agent and CSI pods in `miroir-system`                                                                                                                                                          |
| `role "<app>" does not exist`    | The `DatabaseRole` CR has not reconciled yet                                 | `kubectl -n database get databaserole <app> --context artemis -o yaml`. Read `status.applied` and `status.message`                                                                                                |
| `password authentication failed` | Stale or wrong `POSTGRES_PASSWORD` in the `<app>-postgres` secret of the app | Force-sync the ExternalSecret. Then run `mise run //kube/clusters/artemis:check-postgres <ns> <app>` to test the credential. It connects with the `url` DSN of the Secret, so it tests what the app actually uses |
| WAL directory fills              | No separate `walStorage` volume                                              | Add `walStorage` and apply again                                                                                                                                                                                  |
| Cluster stuck `Initializing`     | CRD not installed                                                            | `kubectl get crd clusters.postgresql.cnpg.io`                                                                                                                                                                     |
| App can't connect                | Wrong Service name                                                           | `postgres-19-rw.database.svc.cluster.local` for shared. `<name>-rw` for dedicated                                                                                                                                 |

## Gotchas

- `xbrowsersyncgo` runs as `PG_APP: signet`. Its database, role and `signet-postgres` secret keep
  the old app name, Signet. If you rename them, the app starts on an empty database.
- Extensions come from `POSTGRES_EXTENSIONS` (or `extensions` on an input provider). An extension
  that needs a library image (pgvector's `vector`, vchord) also needs it in the Cluster's
  `postgresql.extensions`. The base Cluster lists both, so both clusters have them.
- Do not remove old-DB keys from the ExternalSecret of the app in the same cutover apply. If the
  new pods do not go ready, helm-controller rolls back to the previous release. The pods of that
  release still use `envFrom` on the secret. With the old `DATABASE_URL` and password gone, the
  rollback itself crashloops and gets stuck (`pending-rollback`). Keep the old keys in the ES
  template until the new release goes `Ready` once. Then remove them in a follow-up apply. Do not
  patch the _secret_ directly, because ESO reverts drift on owned secrets within seconds. If you
  need a temporary shim, patch the ExternalSecret spec.

- All apps share one Dragonfly memory budget (`resources.limits.memory` in
  `kube/base/database/dragonfly/cluster/dragonfly.yaml`). There is no per-app
  quota. A DB index only prevents key collisions. It does not stop one app from evicting the keys
  of another. If the working set of one app fills the cache, Dragonfly can evict keys from the DB
  index of any other app.
- Never reflect a cert-manager `isCA: true` secret cluster-wide. It contains `tls.key`, the
  private signing key of the CA, beside `ca.crt`/`tls.crt`. Distribute only the public cert,
  through a trust-manager `Bundle` that copies `tls.crt` into a secret that holds only `ca.crt`.
- `Cluster.spec.certificates.serverCASecret` and `clientCASecret` must name a Secret in the
  namespace of the Cluster with a `ca.crt` and no `ca.key`. They point at the cert-manager leaf
  Secrets (`postgres-19-server-cert`, `postgres-replication-cert`), whose `ca.crt` is the issuing
  CA. Never point them at the raw CA Secret names in `cert-manager`. A wrong value gives
  `Warning SecretNotFound` from cloudnative-pg. `Cluster.status.conditions[Ready]` then changes to
  `False`/`ClusterIsNotReady`, even though the pods stay `Running`.
- `monitoring.enablePodMonitor` is deprecated on `Cluster`/`Pooler`. Write a `PodMonitor` by hand
  (`cnpg.io/cluster: postgres-19` selector) instead. The deprecation is in the CNPG API, not in a
  chart version: `kubectl explain
  cluster.spec.monitoring.enablePodMonitor` says "Deprecated: This feature will be removed in an
  upcoming release. If you need this functionality, you can create a PodMonitor manually." The
  operator and the `cloudnative-pg` chart have separate versions. Do not mix them up.
- The image catalog. The Postgres image and every extension image (pgvector, vchord) come from
  the `home-operations-minimal-trixie` `ClusterImageCatalog`, not from `Cluster.spec.imageName`.
  The repo does not write that catalog. [home-operations/cnpg-catalogs](https://github.com/home-operations/cnpg-catalogs)
  publishes it as a signed OCI artifact, and the `cnpg-catalog` OCIRepository in
  `kube/base/cnpg-system/cnpg/catalog/ocirepository.yaml` (applied by the `cnpg-catalog`
  Kustomization) pulls it and checks the cosign signature. The `cnpg-catalog` ArtifactGenerator
  (`catalog/artifactgenerator.yaml`) copies it into the `cnpg-catalog-signed` ExternalArtifact.
  The `cnpg-catalog-signed` Kustomization, which depends on `cnpg-catalog`, applies that artifact
  on both clusters. The generator exists because flate hangs on a
  Kustomization with `path: ./` from an OCIRepository next to a self-applying one
  ([home-operations/flate#1865](https://github.com/home-operations/flate/issues/1865)), which
  stalls the Render Clusters check. Once that is fixed, `cnpg-catalog-signed` can point at the
  OCIRepository again. The OCIRepository pins `ref.digest`
  beside `tag: latest`, so a new catalog arrives only as a Renovate PR. That PR never automerges
  (`.renovate/apps/cnpg-catalogs.json5`), because a change to the PostgreSQL 19 image or to an
  extension image the Cluster selects rolls `postgres-19` on both clusters. A republish that
  changes neither rolls nothing. Do not drop the digest: with `latest` alone, Flux would apply new
  catalogs without review. An extension that needs a library image must be listed in the
  catalog and in the Cluster's `postgresql.extensions`. The vchord `version` on the `Database`
  (`kube/components/postgres/roles/resourceset.yaml`) follows the `-19` tags of
  `ghcr.io/pgsty/cnpg/vchord`, the image the catalog uses (`.renovate/apps/vchord.json5`). That
  PR never automerges. Merge it only with the PR that bumps the catalog digest, after you check
  that the catalog ships that vchord version and the image carries the upgrade script. Keep the
  `cnpg-catalog` Kustomization, `ocirepository.yaml` and `artifactgenerator.yaml`:
  `cnpg-catalog-signed` needs them.
- A catalog change that moves a preloaded extension (`shared_preload_libraries: [vchord]`) can
  leave the instance that still runs the old pod spec crash-looping with
  `FATAL: could not access file "vchord"`. The operator does not recreate it while it is down,
  so the Cluster sits in `Upgrading cluster` with one ready instance. Check that the other
  instance is the primary and runs the new image, then delete the stuck pod. CNPG recreates it on
  the new spec (#4011, both clusters).
- After a catalog bump moves pgvector, the library updates with the image but the SQL extension
  does not. The extension is owned by `postgres`, not the app role, so run it as `postgres`
  through `kubectl exec <primary> -c postgres -- psql -d <db>`. Run `ALTER EXTENSION vector UPDATE`
  in each database that has `vector`, one at a time, and check `pg_extension.extversion`. Rolling back the digest does not
  roll back the SQL.
- The ScheduledBackup cron runs in the local timezone of the pod (k8tz), not UTC. To test, start
  an on-demand `Backup` CR. Do not assume that a schedule is overdue.
