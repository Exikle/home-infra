# Media Stack — home-infra

`ls kube/clusters/artemis/apps/media/` is the roster. The tables below record only the role of
each app, which the tree does not show. To read an image, run
`grep -h -A1 'repository:' kube/clusters/artemis/apps/media/<app>/app/helmrelease.yaml`.

## Architecture

These apps live in `kube/clusters/artemis/apps/media/`.

### Acquisition

| App           | Role                                                                                            |
| ------------- | ----------------------------------------------------------------------------------------------- |
| `sonarr`      | TV (single instance, native `id.dcunha.io` OIDC, one user, see `identity-stack.md`)             |
| `radarr`      | Movies (native `id.dcunha.io` OIDC, one user, see `identity-stack.md`)                          |
| `prowlarr`    | Central indexer manager → syncs to Sonarr and Radarr (autobrr uses IRC announces, not Prowlarr) |
| `sabnzbd`     | Usenet downloads                                                                                |
| `qbittorrent` | Torrents. Single container, no VPN sidecar                                                      |
| `qui`         | qBittorrent web UI + cross-seed automation. Upstream autobrr, not a fork                        |
| `autobrr`     | IRC announcers for private trackers (`id.dcunha.io` OIDC)                                       |
| `bazarr`      | Subtitles (behind the gateway OIDC policy, own auth off, see `identity-stack.md`)               |
| `recyclarr`   | Quality profile sync (CronJob, so no Service and no route)                                      |
| `trawl`       | Camoufox/Firefox-based challenge solver, `:8191`. Dragonfly index 5 cache                       |

immich also lives in `media`. It moved from `default`. It has three Kustomizations
(`immich-app`, `immich-microservices`, `immich-machine-learning`), and it uses the shared CNPG
cluster. immich is a photo library and not part of the Arr chain. For that reason, it is not in
the tables above.

### Playback and requests

| App     | Role                                                                                                                       |
| ------- | -------------------------------------------------------------------------------------------------------------------------- |
| `silo`  | Media server: `silo.dcunha.io` (native) + `jellyfin.dcunha.io` / `silo-jf.dcunha.io` (Jellyfin-compatible API). See § Silo |
| `seerr` | Requests: `seerr.dcunha.io` and `requests.dcunha.io`                                                                       |
| `miru`  | Playback stats for silo: `miru.dcunha.io`, LAN and admins only. Its silo key is a full admin key, for approvals            |

### Books, comics, documents

| App         | Role                                                                                                                             |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `alcove`    | Ebook and audiobook library at `books.dcunha.io`, shared Postgres, OIDC. Receives books and audiobooks from shelfmark            |
| `shelfmark` | Book search/ingest at `booksearch.dcunha.io`, `:8084`, OIDC, talks to Prowlarr on `:80`                                          |
| `rensaio`   | Manga downloader, `:9833`, PUID 99 / PGID 100 (not the usual 1000), library at `downloads/kaizoku`                               |
| `dogear`    | Book tracker (Dogear, our image) at `dogear.dcunha.io`, `:8080`, public on `edge-gateway` behind the bot challenge               |
| `komf`      | Metadata for Komga (KomfGo, our Go port of komf, stateless, matches live in Komga links). Komga itself lives in `default`        |
| `paperless` | Document management: shared Postgres + Dragonfly index 1, plus `paperless-tika` and `paperless-gotenberg` sidecar kustomizations |

### Chat

| App         | Role                            |
| ----------- | ------------------------------- |
| `thelounge` | Self-hosted IRC client, `:9000` |

## Scale-to-zero — read this before diagnosing "X is down"

Several media apps carry `components/zeroscaler`. This component is an HPA with
`minReplicas: 0`. It scales the Deployment down and back up on an external `probe_success`
metric. The set of apps that carry it changes, so this file does not list them. Use these
commands:

```bash
grep -rln 'components/zeroscaler' kube/clusters/artemis/apps/   # the tree
kubectl get hpa -A --context artemis                             # what is actually live
```

These are the facts that catch people out:

- A zeroscaled app normally sits at 1 replica, but 0 is legal. Read
  `kubectl get hpa -A --context artemis` before you call it an outage.
- `kubectl rollout restart` does nothing on a Deployment at zero replicas. To force a restart,
  first wake the app (open its hostname), and then restart it. You can also delete the running
  pod.
- The component is not only in `media`. `default/komga` carries it too, so a zeroscaler failure
  across the cluster also stops Komga. For that reason, the grep above covers every namespace.
- The whole scheme depends on one blackbox-exporter and one metric series. If every zeroscaler
  app looks down at the same time, suspect the metric path, not the apps (§ The wake-up path is a
  chain).
- The apps never idle, because every HPA reads the same metric, and that metric is a NAS probe.
  All of them select `probe_success{job="blackbox-tcp"}` with no per-app label. `Probe/tcp` in
  `observability` has exactly one static target:
  `truenas.external-endpoints.svc.cluster.local:2049`. Nothing in the tree overrides
  `ZEROSCALER_JOB_NAME` or `ZEROSCALER_METRIC_NAME`. So the component is a gate on TrueNAS
  availability, not an idle-scaler. The apps stay at 1 while the NAS answers. One failed NFS
  probe scales all of them to zero together.
  Decision ([#2767](https://git.dcunha.io/Exikle/home-infra/issues/2767)): leave it as it is. Do
  not drop it, do not add per-app probes, and do not rename it. The `HPAScaleToZero` feature gate
  in `kube/clusters/artemis/talos/controlplane.yaml.j2` stays. Do not open this again as cleanup.

### The wake-up path is a chain, and blackbox-exporter is only its first link

The HPA reads its metric through `observability/prometheus-adapter`. If the adapter breaks, every
zeroscaled app stays at zero while the probes are green. The chain and the commands that
diagnose it are in `observability.md` § prometheus-adapter is a cluster-wide dependency, not an
observability nicety, which wins.

## Critical Rules

- Never turn on "Remove Completed" in the download client settings of Sonarr or Radarr.
  cross-seed needs the files to stay.
- Prowlarr is the indexer source of truth. Never add indexer API keys directly to Sonarr,
  Radarr or Bazarr.
- cross-seed is built into qui. Do not deploy it as a separate app.
- The K-drama and C-drama routing lives in seerr, not in git. seerr knows only "normal" and
  "anime". So two Override Rules on the Sonarr service do the routing. TMDB original language
  `ko` goes to the Korean Dramas profile and `/media/kdrama`. `zh|cn` goes to the Chinese Dramas
  profile and `/media/cdrama`. seerr skips the rules for anime TV, so anime keeps its own route.
  To list the rules, call `GET /api/v1/overrideRule`.
- Recyclarr owns the quality profiles (`recyclarr/app/resources/recyclarr.yml`). The
  configuration refers to them by TRaSH `trash_id`, not by name. A reference by name silently
  stops matching when the guide renames a profile. For example, `SQP-1 (2160p)` became
  `[SQP] SQP-1 (2160p)`, and its scores went to 0.
- The SABnzbd incomplete directory is on the NFS media share
  (`/media/downloads/usenet/incomplete`). It is on the same filesystem as `complete`, so a
  finished job is a rename, not a copy across filesystems. A move to block storage needs a new
  volume, and it turns every unpack into a copy. Do not move it while jobs are queued.

## Internal Cluster DNS (pod-to-pod)

Always use the cluster-local DNS name, never an external one. The arr apps and qBittorrent
listen on `:80`, not on their upstream default ports. The app-template
`service.app.ports.http.port` anchor is `80` for all of them. If you connect one app to another
on the upstream default port, the connection is refused.

```text
http://sonarr.media.svc.cluster.local:80
http://radarr.media.svc.cluster.local:80
http://prowlarr.media.svc.cluster.local:80
http://qbittorrent.media.svc.cluster.local:80
http://bazarr.media.svc.cluster.local:80
http://qui.media.svc.cluster.local:80
http://seerr.media.svc.cluster.local:80
http://autobrr.media.svc.cluster.local:80
http://sabnzbd.media.svc.cluster.local:8080
http://trawl.media.svc.cluster.local:8191
http://immich.media.svc.cluster.local:2283
http://immich-ml.media.svc.cluster.local:3003
```

| App           | Correct port | Wrong (upstream default, and what old docs said) |
| ------------- | ------------ | ------------------------------------------------ |
| `sonarr`      | `80`         | `8989`                                           |
| `radarr`      | `80`         | `7878`                                           |
| `prowlarr`    | `80`         | `9696`                                           |
| `qbittorrent` | `80`         | `8080`                                           |
| `bazarr`      | `80`         | `6767`                                           |
| `autobrr`     | `80`         | `7474`                                           |
| `qui`         | `80`         | `7476`                                           |
| `seerr`       | `80`         | `5055`                                           |
| `sabnzbd`     | `8080`       | (none, `8080` is correct here)                   |

`:80` is not used by every app in this namespace. Only the apps above were normalized. Every
other app keeps its upstream port. So the guess `:80` fails as often as the guess `8989`:

| App                   | Port(s)                                  |
| --------------------- | ---------------------------------------- |
| `silo`                | `8080` native, `8096` jf, `9091` metrics |
| `alcove`              | `8080` http, `8081` metrics              |
| `paperless`           | `8000`                                   |
| `paperless-tika`      | `9998`                                   |
| `paperless-gotenberg` | `3000`                                   |
| `shelfmark`           | `8084`                                   |
| `komf`                | `8085` http, `8081` metrics              |
| `rensaio`             | `9833`                                   |
| `thelounge`           | `9000`                                   |
| `trawl`               | `8191`                                   |
| `dogear`              | `8080` http, `8081` metrics              |
| `miru`                | `8080`                                   |

Before you connect an app, make sure of the port. The Service is the source of truth. The
anchor only tells you what was intended:

```bash
kubectl get svc -n media <app> --context artemis -o jsonpath='{.spec.ports}'
```

`autobrr` and `qui` also expose a metrics port (`9094` and `8080`). The set of scraped apps
changes, so this file does not list it. To see which `media` apps are scraped, list the
`VMServiceScrape` objects:

```bash
kubectl get vmservicescrape -n media --context artemis
```

## SABnzbd Server Priority

The live `sabnzbd.ini` on the PVC is the source of truth. This table records the intent behind
the order. Do not use it as a snapshot of the live state.

| Priority | Server                 | Host                     |
| -------- | ---------------------- | ------------------------ |
| P0       | Frugal US              | news.frugalusenet.com    |
| P0       | Frugal EU              | eunews.frugalusenet.com  |
| P1       | NewsGroup Direct - 1TB | news.newsgroupdirect.com |
| P2       | Frugal Bonus           | bonus.frugalusenet.com   |
| P3       | Blocknews - 300GB      | usnews.blocknews.net     |

The two unlimited Frugal servers share P0 on purpose. SABnzbd uses the servers of one priority
in turn (round-robin). So US and EU work as one pool, and neither one is a fallback for the
other. The block accounts below them have a strict order. SABnzbd uses the metered accounts only
when an article is missing from the servers above.

The provider credentials are only in `sabnzbd.ini`, not in 1Password. The `sabnzbd` item in
1Password holds only the API keys.

## qBittorrent

There is no Gluetun sidecar and no VPN. The HelmRelease has a single `app` container. A
`grep -c gluetun` over the whole app directory returns 0. Torrent traffic leaves the cluster
directly through a second `LoadBalancer` Service (`service.bittorrent`). That Service is pinned
to `10.10.99.95` with `io.cilium/lb-ipam-ips`, and it sets `externalTrafficPolicy: Local`.

- Torrenting port: `31288` (`QBT_TORRENTING_PORT`, exposed on the `bittorrent` LB Service). UPnP
  is off in the app and on the UCG. The internet reaches the port only through a manual UCG port
  forward `31288 → 10.10.99.95`. The forward is kept on purpose for peer connections. It is not
  in OpenTofu.
- DHT, PeX and Local Peer Discovery are off (private trackers only).
- qui Automation applies the seeding rules in this order. Every delete rule removes only the
  torrent. Only the orphan scan below deletes files:
    1. qui removes a torrent that is unregistered on its tracker (`IS_UNREGISTERED`, for example
       "Torrent has been deleted.") and that seeded for ≥ 1 day. The day gives Sonarr and Radarr
       time to import.
    2. qui removes cross-seeds (tag `cross-seed`) after 7 days, at any ratio, linked to the
       library or not. Cross-seeds download nothing, so they have no hit-and-run requirement.
       The original sets the seed time. A cross-seed has no reason to seed after the original
       is done.
    3. qui removes originals on Luminarr, DigitalCore, Rastastugan, HD-Space and BakaBT with
       `HARDLINK_SCOPE = none` after 7 days, at any ratio.
    4. qui removes originals on every other tracker with `HARDLINK_SCOPE = none` at
       ratio ≥ 1.1 AND 7 days.
    5. qui pauses everything else at ratio ≥ 1.1 AND 7 days.

    The rules remove only the torrent for this reason. The qui action
    `deleteWithFilesPreserveCrossSeeds` finds shared files by an identical content path. An
    original with a folder layout and cross-seeds with a file layout of the same release (The
    Wind Rises, 2026-09-30) did not match. So the delete of the original took the data of the
    cross-seeds. The orphan scan reads every file path that each torrent refers to, so it cannot
    make that mistake.
    The trackers in rule 3 use time only, because ≤ 5 days of seeding satisfies the hit-and-run
    rule of each one (checked 2026-09-30). AvistaZ is not in the list. It needs 72h + 2h/GB,
    which is more than 7 days above about 48 GB. Add a new tracker to rule 3 only after you read
    its rules. To read the live automation rules, run `select row_to_json(a) from automations a`
    in the `qui` database.

- The qui orphan scan runs every day with auto-cleanup (60 min grace, ≤1000 files per run). It
  deletes files under the torrent save paths that no torrent refers to. It deletes anything that
  you put into `torrents/complete` by hand. If you delete a hardlinked file there, only the link
  in the download folder goes, and the library copy stays. Auto-cleanup does not run after a
  partial scan. A scan is partial when the save path of a torrent no longer exists. To unblock
  it, remove that torrent (its files are already gone).
- The global share limits in qBittorrent are off. qui does this work.
- qBittorrent carries `components/zeroscaler`. It does not idle out when nothing downloads. The
  HPA reads a shared `probe_success` metric, not the traffic of this app, and the app stayed at
  one replica the whole time. See § Scale-to-zero.

## autobrr

- A dropped IRC network does not come back without help. A tracker restarts its IRC services,
  and the reconnect fails (for example with `SASL negotiation failed`). autobrr then holds the
  network in an error state and never tries again. The `irc-watchdog` CronJob runs every 15 min
  (`app/resources/irc-watchdog.sh`). It uses its own API key, `AUTOBRR_WATCHDOG_API_KEY`, in the
  `autobrr` 1Password item. It restarts the networks that are unhealthy with a connection error.
  It fails if any network is still unhealthy after that. It never restarts a network that is only
  slow to join. A restart during a connect leaves the network stuck in `JoiningChannels`
  (“invalid state transition”), and only a pod restart clears that.
- Alert on the watchdog, not on the IRC metrics of autobrr.
  `autobrr_irc_channel_monitored_total` and `…_last_announced_timestamp_seconds` showed Luminarr
  as live through a 20-hour outage. `AutobrrIrcNetworkDown` fires when the watchdog has not
  passed for an hour. The `healthy` field of the API is the only reliable signal.
- Filters 1–3 exclude the categories that are not video (`except_categories`).

## Silo

Silo replaced Jellyfin on 2026-10-27. It serves `jellyfin.dcunha.io`, together with its native
`silo.dcunha.io` and `silo-jf.dcunha.io`. Do not deploy Jellyfin again to fix a gap in silo. Fix
silo, or the gateway rule in front of it. The `jellyfin` kopiur lineage still holds the old
Jellyfin configuration (`kopiur.md` § Retiring an app does not purge its backups).

All of the state of silo is in shared Postgres (`kube/components/postgres`). So it has no PVC and no
kopiur backup. If the pod is lost, nothing is lost that is not in Postgres or that silo cannot make
again.

- Images live on NFS, not on a PVC. Artwork and the bundled jellyfin-web are mounted from
  `/mnt/atlas/media/.silo/{artwork,compat}`. Artwork is trickplay, chapter images, TMDB/TVDB
  caches, and copies of sidecar posters and NFO images. Artwork filled a 10Gi miroir PVC in six
  days. Silo cannot serve the sidecar images of the arrs or the `.trickplay` folders of Jellyfin
  where they are. It always copies them or makes its own. So this space is not a duplicate by
  accident. The hidden `.silo` directory is outside every library root
  (`/media/{movies,tv,anime,kdrama,cdrama}`), so no scan reads it.
- `SECRET_KEY` is in 1Password (`artemis/silo`, field `SECRET_KEY`). It encrypts the JWT
  secret, the AI-provider keys and the push keys in the database. A Postgres restore is useless
  without it. Never make a new one.
- New files arrive by webhook. Sonarr and Radarr each have a "Silo" webhook into the built-in
  `silo.autoscan.arr-webhook` source of silo. The global autoscan switch must be on. If it is
  off, silo accepts the webhooks (202) and silently drops them. The full scan runs every night
  (`scanner.schedule` `0 4 * * *`). Real-time monitoring reports `unsupported_filesystem` on NFS
  and does nothing. autopulse did this job for Jellyfin, and it was retired with Jellyfin.
- Silo has its own edge rate-limit rules. `BackendTrafficPolicy/silo` uses
  `mergeType: JSONMerge` on the `silo-app` route. It states only its two rate-limit rules and
  gets everything else (compressor, buffer, retry, keepalive, timeout) from `network/edge`.
  JSONMerge replaces whole arrays, so silo's rules replace the rules of `edge`. The login rule
  of the gateway matches `api/v1/auth/.*`. If it applied, it would throttle TV sign-in (device
  polling every 3s) and token refresh. Silo limits only `^/api/v2/auth/(login|device/start)$`.
  silo retired the v1 auth paths: `POST /api/v1/auth/login` returns `410 Gone` (checked
  2026-11-18), so v1 needs no limit. `mergeType: StrategicMerge` still does not work here. It
  appends the rules of the route to the rules of the gateway, so the login rule of `edge` stays.
- Silo accepts Jellyfin user IDs with or without dashes since build-3845 (upstream commit
  `5a6c64b1`, 2026-11-05). The Lua rewrite policy `EnvoyExtensionPolicy/silo-jellyfin` that
  added the dashes was removed.
- Silo took over the identity of Jellyfin, so the Jellyfin apps did not have to sign in again.
  `jellyfin_compat.server_id` is the ID of Jellyfin, `server_name` is `Artemis`, and
  `public_url` is `https://jellyfin.dcunha.io`.
- Old Jellyfin device sessions keep the old Jellyfin user ID as `pseudo_user_id`, because the
  apps continue to call `/Users/<that id>`. A new login gets the derived ID of silo,
  `uuid5(3dfcc388-bf95-5572-bc16-7f1a375992dd, "<user id>:<profile id>")`.
- Seerr signs users in through silo. So the `jellyfinUserId` of each Seerr user is the derived
  ID of silo. The silo session that Seerr holds for that user was moved to the same ID. The
  media server of Seerr is `silo.media.svc.cluster.local:8096`, which uses the `sa_` API key of
  silo.
- The settings live in the database. You change them through the admin API
  (`/api/v2/admin/...`, key in `artemis/silo/API_KEY`). A `PUT` needs `If-Match` with the
  ETag from a `GET`. The transcode scratch space is `/tmp/silo-transcode`, on an emptyDir with a
  30Gi limit.
- Requests made in silo go to Seerr through the `silo.requests.seerr` plugin, in
  `requester_mode: mapped`. The plugin matches each requester to a Seerr user by email. So the
  Seerr user emails are kept equal to the silo emails, and the per-user permissions of Seerr
  decide approval. When a requester has no Seerr user, the plugin creates one with no password.
  Seerr allows that only while its email agent is on. So email is on, against an SMTP host that
  does not exist (`127.0.0.1:25`). The password and notification mails fail and are logged.
  Nothing is sent.
- GPU: the Arc A380 through a DRA claim (`ResourceClaimTemplate/silo-gpu`). Silo took the claim
  over from Jellyfin when Jellyfin was retired. So silo runs on `talos-gpu-01`. See `gpu.md`.

### Silo upgrades

A 0.x minor can change the database, and upstream supports no downgrade. So take a dump of the `silo`
database before you upgrade. The dump holds session tokens, so encrypt it before it reaches the disk.
It leaves out the rows of the activity and operational logs, as Silo's own backup does. They are two
thirds of the database, and a restore without them writes much less.
The barman backup is only the second safety net: it holds all of `postgres-19`, so one database needs
a temporary recovery cluster.

Do not copy the database inside `postgres-19` with `CREATE DATABASE ... TEMPLATE`. On 2026-12-30 that
kept the NVMe disk of `talos-cp-01` busy for 8 minutes. The replica kept dropping, and commits of
other apps waited for up to 4 minutes. A dump only reads, and no commit was seen waiting for the replica.

Set these first, in bash from `kube/clusters/artemis`. Run each later command only if the one before
it passed. `postgres-19-1` must be the primary.

```bash
k() { kubectl --context artemis "$@"; }
pg() { k exec -n database postgres-19-1 -c postgres -- psql -v ON_ERROR_STOP=1 "$@"; }
hr() { k get helmrelease silo -n media -o jsonpath="{$1}"; }
hrwait() { k wait helmrelease silo -n media --timeout=10m --for=jsonpath="{$1}"="$2"; }
tag=.spec.values.controllers.silo.containers.app.image.tag
set -o pipefail
umask 077
dump=~/silo-before-upgrade.dump.gpg
key=$(op read op://artemis/silo/SECRET_KEY)
crypt() { gpg --batch --pinentry-mode loopback --passphrase-fd 3 "$@" 3<<<"${key:?}"; }
waits() {
  pg -Atc "SELECT count(*) || ' waiting, longest ' || coalesce(max(now() - query_start), '0')
    FROM pg_stat_activity WHERE state = 'active' AND backend_type = 'client backend'
    AND datname <> 'silo_restore' AND wait_event IN
    ('SyncRep', 'WALWrite', 'WalSync', 'WalWrite', 'WalInitSync', 'WalInitWrite')" \
    -c "SELECT 'replica ' || coalesce(max(state), 'gone') FROM pg_stat_replication"
}
```

The dump opens only with this `SECRET_KEY`, so do not change the key before the upgrade is settled.

To upgrade:

1. Read the release notes and the new files in `migrations/sql` upstream.
2. Make sure that `$dump` does not exist, and that this prints nothing:
   `pg -Atc "SELECT datname FROM pg_database WHERE datname ~ '^silo_'"`. Otherwise settle the earlier
   upgrade first. Then make sure that nobody is watching. Silo is down from the next step until the
   upgrade is done.
3. Stop Silo and dump its database. Suspending does not stop a Helm action that is already running, so
   the two `hrwait` lines wait until the controller has seen the suspend. The last command reads the
   whole dump back and writes nothing, so it fails on a dump that is cut off. If either dump command
   fails, delete `$dump` before you try again.

    ```bash
    flux --context artemis suspend kustomization silo -n media
    flux --context artemis suspend helmrelease silo -n media
    hrwait .spec.suspend true
    hrwait .status.observedGeneration "$(hr .metadata.generation)"
    k scale deployment silo -n media --replicas=0
    k wait pod -n media -l app.kubernetes.io/name=silo --for=delete --timeout=120s
    k exec -n database postgres-19-1 -c postgres -- pg_dump -d silo -Fc \
      --exclude-table-data='activity_log*' --exclude-table-data='operational_logs*' |
      crypt -c --cipher-algo AES256 --compress-algo none -o "$dump"
    crypt -qd "$dump" | k exec -i -n database postgres-19-1 -c postgres -- pg_restore -f /dev/null
    ```

    To cancel before step 4, run these. Flux alone leaves Silo at 0, because drift detection ignores
    replicas.

    ```bash
    flux --context artemis resume helmrelease silo -n media --wait=false
    k scale deployment silo -n media --replicas=1
    flux --context artemis resume kustomization silo -n media --wait=false
    k rollout status deployment silo -n media --timeout=5m
    ```

    Then delete `$dump`, but only if you made it in this upgrade.

4. Run `test-ks media silo` from the worktree. Run `hrwait $tag '<new tag>@<digest>'`, then
   `flux --context artemis resume helmrelease silo -n media`. Helm sets the Deployment back to 1
   replica with the new image. A new image can be over 1 GB. If the pull takes more than 5 minutes,
   Helm rolls back and tries again, which looks like a failed upgrade. Check the pod events first.
5. Check Silo, then land. Delete `$dump` when the upgrade is settled.

If the upgrade fails, suspend the HelmRelease first. Its remediation can put the old image back on
the migrated database by itself.

To go back, try the old image on the migrated database first, and lose no data. For 0.24.0 that works:
`build-3950` started and served on the 0.24.0 schema (rehearsed 2026-12-30). Test it again for each
later minor. Do not use `silo --migrate-down-to`. It left one of the five 0.24.0 migrations in place.

Make sure that `main` has the old tag and that its artifact is live. Then put the old image back. The
Kustomization needs `--wait=false`, because it waits for the HelmRelease, which is still suspended.

```bash
flux --context artemis resume kustomization silo -n media --wait=false
hrwait $tag '<old tag>@<digest>'
flux --context artemis resume helmrelease silo -n media
```

If the Deployment has the old image but is still at 0, scale it to 1 by hand. Helm changes nothing when
the old version is still its last release.

Delete `$dump` when the old version is settled.

If the data itself is damaged, go back to the dump. Everything after the dump is lost, and so are the
activity and operational logs. A restore writes to the same disks, and nobody has measured that load
live. `pv` slows the table data down, but not the index builds at the end.

1. Stop Silo with the commands of step 3 above, up to `k wait pod`. Do not make a new dump.
2. Check the free space on both instances. Go on only with at least 10 GB free on `data` and 4 GB on
   `wal`. A full volume stops every app that uses `postgres-19`.

    ```bash
    for n in 1 2; do
      k exec -n database "postgres-19-$n" -c postgres -- \
        df -h /var/lib/postgresql/data /var/lib/postgresql/wal
    done
    ```

3. Restore beside the live database:

    ```bash
    pg -c 'CREATE DATABASE silo_restore OWNER silo'
    crypt -qd "$dump" | pv -L 256k |
      k exec -i -n database postgres-19-1 -c postgres -- pg_restore -d silo_restore --exit-on-error
    ```

    Meanwhile, set the same definitions in a second shell and run `waits` every few seconds. Stop the
    restore if the longest wait passes 5 seconds, or if the replica is not `streaming`. After a stopped
    or failed restore, run `pg -c 'DROP DATABASE silo_restore WITH (FORCE)'` immediately, because
    `pg_restore` can keep running in the pod. A lower `-L` helps only if the table data caused the
    waits, not the index builds.

4. Swap the databases. This needs zero connections to `silo`, and it is safe to run again if it fails:

    ```bash
    pg --single-transaction -c 'ALTER DATABASE silo RENAME TO silo_failed' \
      -c 'ALTER DATABASE silo_restore RENAME TO silo'
    ```

5. Clear the Redis data of Silo, which is index 6 only. Never use `FLUSHALL`: other apps share it.

    ```bash
    k exec -n database "$(k get pod -n database -l app=dragonfly,role=master -o name)" \
      -c dragonfly -- redis-cli -n 6 FLUSHDB
    ```

6. Keep Silo at 0 and put the old image back as above, with the same check for 0 replicas. If you
   resume the HelmRelease while it has the new tag, the new version migrates the database again.
7. Drop `silo_failed` and delete `$dump` when Silo works.

## seerr (formerly Jellyseerr)

- One HTTPRoute carries both `seerr.dcunha.io` and `requests.dcunha.io`. It is attached to
  `edge-gateway`. The Service port is `80`.
- Tag Requests is on (tags go to Sonarr and Radarr).
- The Streamyfin push webhook is off. It posted to the Streamyfin plugin inside Jellyfin, which
  was removed with Jellyfin. silo has no equivalent endpoint.

## Data layer

Media apps that need a database or a cache use the shared Postgres and Dragonfly in `database`,
not their own. `postgres-dragonfly.md` wins, and its index registry is the list of Dragonfly
users. To list the Postgres users, run
`grep -rln 'components/postgres' kube/clusters/artemis/apps/media/`.

## TrueNAS NFS

- The server, the path and the mount point are in `storage.md` § NFS Media Mount, which wins.
- The NFS share sets `mapall_user = "kubernetes"` and `mapall_group = "kubernetes"` (UID 1000)
  in `terraform/stacks/truenas/nfs.tf`. So every write lands on the NAS as UID 1000.
- `rensaio` is the exception in the pod. It runs as PUID 99 / PGID 100.
