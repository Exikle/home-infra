# CI — home-infra

This file explains how Forgejo Actions runs here. It covers the `oci-push` workflow that builds
the Flux artifacts of this repo, the container builds for `nightport/containers`, the runner that they
all share, and the reasons behind each. Manifests under `kube/clusters/*/` carry no comments
(`yaml-conventions.md` § No Comments in Manifests), so the reasons live here.

Tekton (`tekton-system`, `forgejo/tekton-runner`) was retired on 2026-10-27. Every workflow now runs
on the plain `forgejo-runner`. Do not bring Tekton back to work around a runner limit. Fix the
runner.

---

## Where the workflows live

| Piece                               | Where                                                                   |
| ----------------------------------- | ----------------------------------------------------------------------- |
| The jobs themselves                 | `nightport/forgejo-workflows`, `.forgejo/workflows/*.yaml` (reusable)   |
| The callers (triggers, concurrency) | each repo's `.forgejo/workflows/`, pinned to a forgejo-workflows commit |
| The job image                       | `ci-toolbox` in `nightport/containers` (`apps/ci-toolbox/`)             |
| The runner, its labels and podspecs | `kube/apps/forgejo/forgejo-runner/artemis/resources/`                   |
| The remote image builder            | `kube/apps/forgejo/buildkit/`                                           |

A change to a shared workflow reaches a repo only when the pin of that repo moves. A pin is a
commit sha. Renovate moves pins through the `forgejo-workflows` manager in `nightport/renovate-config`.
To test a change before it is on `main`, do these steps:

1. Push the change to a branch of `forgejo-workflows`.
2. On a test branch of the caller repo, point the caller at that commit.

Test `oci-push` against scratch repositories, never the real ones. A test caller passes its own
`forgejo-oci-url` and `registry-oci-url` (for example `…/exikle/ci-plain-runner-test`). Do not run
against the real URLs from a branch. The run moves the `main` tag onto a branch commit, and Flux
deploys it.

---

## The runner

`forgejo-runner` is the upstream Forgejo runner. The k8s plugin of Erwan Leboucher runs beside it
as a native sidecar. Every job is its own pod in `forgejo`. The pod is built from the podspec that
the label of the job names.

| Label                                      | Podspec                | Use                                                                   |
| ------------------------------------------ | ---------------------- | --------------------------------------------------------------------- |
| `ubuntu-latest`, `ubuntu-24.04`, `default` | `podspec-default`      | Everything that needs no special mounts. CPU limit of 2               |
| `ubuntu-latest-2cpu`                       | `podspec-default-2cpu` | For a slow test job: a CPU request of 2 and no CPU limit              |
| `buildkit`                                 | `podspec-buildkit`     | Image builds. It mounts the buildkitd client cert                     |
| `docker`, `multiarch`                      | `podspec-dind`         | A privileged dind sidecar, for workflows that need dockerd            |
| `talos`                                    | `podspec-talos`        | talosctl jobs. It mounts a Talos API service account                  |
| `cluster-release` (own runner, capacity 1) | `podspec-release`      | The `oci-push` jobs that publish a cluster artifact. No actions cache |
| `gate` (own runner, capacity 2)            | `podspec-gate`         | Tiny jobs that only call the API or git (50m CPU). No actions cache   |

The CPU limit on `podspec-default` limits how much CPU one job can take. CI load on a full node made
Homebridge miss its liveness probes and restart (2026-12-28). Several jobs together can still fill a
node. `podspec-default-2cpu` has no CPU limit on purpose, so use it only for a job that needs more
than 2 cores.

Reloader ignores `forgejo-runner-configmap`, because a restart of the runner cancels jobs that do
not finish within 3 minutes. The plugin reads the podspec for each new job, so a podspec change needs no
restart. After a change to `runner.yaml`, restart the runner by hand when no jobs run.

Keep the runner and the plugin on the same major version. The plugin protocol changed between 12.x
and 13.x, and a mismatched pair does not run jobs. Renovate does not group the two images. So when
one of them gets a major bump, hold it until the other one has the same major.

The plugin has these behaviours, which the chart does not make clear:

- `container:` in a workflow replaces the main image of the podspec. It keeps everything else:
  volumes, mounts, env, and resources. That is how `buildkit` jobs run `ci-toolbox` and still get
  `/buildkit-certs`. The image must have `sh`, because the main command of the plugin is
  `sh -c 'mkdir … && sleep'`.
- Job pods carry the label `app.kubernetes.io/managed-by: forgejo-runner`. The plugin ignores pod
  labels that you set in a podspec. Select job pods by that label. The NetworkPolicy of buildkit
  does this.
- The actions cache works from job pods of the main runner only. `actions/cache` connects to the
  cache server of the runner on 8088/8089. It lives on the `forgejo-runner-cache` PVC
  (`/data/cache`), so it survives a runner restart. The `cluster-release` and `gate` runners run
  with `cache.enabled: false`, so a cache step there always misses.
- Keep the chart's default `Recreate` strategy on the runner. Two runner pods cannot share the cache:
  a new pod that starts while the old one still holds `bolt.db` logs `Could not start the cache
  server` once, and runs without a cache until its next restart (2026-12-26). `Recreate` covers
  rollouts only, so restart with `kubectl rollout restart`. A deleted or evicted pod is replaced at
  once and can still overlap.
- The cache is scoped to the repo, not the branch. Any run that is not from a PR (a push, a
  `workflow_dispatch` from any branch, a merged PR's `closed` event) saves into one shared space.
  A `pull_request` run saves into its own PR's space, reads that first and then the shared space,
  and never reads another PR's. So a PR restores what `main` saved, and a PR cannot poison `main`.
  A `workflow_dispatch` from a feature branch can write what `main` later restores. That is
  accepted, because anyone who can start one can already push to `main`. Runner 13.x serves only the v1 cache API, and
  `@actions/cache` picks v1 on its own off github.com.
- The memory limit of the plugin sidecar is raised to 512Mi. Upstream reports that the 128Mi of the
  chart runs out of memory at capacity 3. This runner runs at a higher capacity. To read it, run
  `grep capacity: kube/apps/forgejo/forgejo-runner/artemis/resources/runner.yaml`.

---

## The two clocks, now only one

A change to a shared workflow has two halves. One half is the pin of the caller, which Forgejo reads
from git on each run. The other half is the shared workflow at that pin. Both halves are in git.
There is no cluster half. If a change to a shared workflow breaks `oci-push`, revert the pin of
the caller. Nothing in the cluster has to change first.

The runner labels are the one cluster dependency that is left. If a workflow asks for a label that
the runner does not offer, the job waits in the queue forever and reports nothing. Before you land
a workflow that uses a new label, do these steps:

1. Add the label and its podspec to the runner.
2. Make sure that the label exists with `fjo api /admin/actions/runners`.

---

## `oci-push`

The caller in this repo (`.forgejo/workflows/oci-push.yaml`) first runs a `changes` job. That job
picks the clusters that the push reaches (`commit-style.md` § Frostlink). Then it runs one job per
picked cluster. Before that, it runs `scripts/check-root-lists.sh` on the commit that ships, and a
missing namespace stops the publish on both clusters. Render cannot do that alone: a PR can merge with
checks from an older `main`. After a stopped publish, the push that repairs the list or the script
publishes both clusters, because the commit before it fails its own copy of the check. Each of these jobs calls the shared `oci-push`
workflow, which is one job with one step. It runs on the `runner-label` that the caller passes
(`cluster-release`) with the `ci-toolbox` image. The step does this:

1. It shallow-clones the commit. The `path` input names the folder that becomes the artifact
   root, and `ignore-paths` names what to leave out. This repo passes `path: .` and an ignore
   list per cluster. So each artifact holds `kube/apps/`, `kube/base/`, `kube/components/` and the
   Flux folders of one cluster. It does not hold the other cluster or its app folders, `talos/` or `bootstrap/`.
2. In the background, it releases to the Forgejo mirror (`oci://git.dcunha.io/exikle/<cluster>`).
3. In the foreground, it releases to the standalone registry of the cluster
   (`registry.dcunha.io` for Artemis, `registry.frostlink.dev` for Frostlink). Then it sends a
   ping to Flux.
4. It waits for the mirror. If the mirror release failed, the run fails.

"Release" is `flux push artifact` → `flux tag artifact --tag main` → `cosign sign` → `cosign verify`.
The job tries each part up to 3 times. Flux reads only the standalone registry. So the webhook
fires as soon as that copy passes verification, about 20s after the job starts. It does not wait
for the mirror.

Keep the mirror. Each standalone registry is apoci (`fediverse/apoci`), which runs inside its own
cluster. So Flux bootstraps a cluster from a registry that the cluster hosts. The Forgejo copy on
Hestia is the only artifact that survives when the cluster is down.

A missed webhook ping never fails the run. Flux finds the artifact on its next poll. The Frostlink
receiver has a grey DNS record that points at the node, and CrowdSec exempts the
`flux-webhook.frostlink.dev` host from the bot challenge (`crowdsec.md` § What is never
challenged).

The workflow has one step, not five, because each extra step costs time (§ Workflow shape — what
costs time).

---

## `render` — the clusters that a change reaches

`.forgejo/workflows/render.yaml` runs in three cases:

- On each push to `main` that changes a folder Flux reads: `kube/apps/`, `kube/base/`,
  `kube/components/`, or a cluster's `apps/` or `flux/`.
- On each pull request, whatever it changes.
- By hand (`workflow_dispatch`).

It is one job, `Result`, on purpose. Each extra job is a pod and a `needs:` hop (§ Workflow shape).
The old chain of `changes`, one render job per cluster, and `Result` spent about 20s of an 80s run
on that.

1. The first step picks the clusters. A change under `kube/base/` or `kube/components/`, or
   to the `base/` or `ks.yaml` of an app, reaches both. So does a change to `.mise/config.toml`: its mise-config pin sets the flate version, and a
   new flate must render both clusters before it merges. `render.yaml` itself, which pins
   flux-schema, and `scripts/check-schema-report.py` also reach both. A change under
   `kube/clusters/<cluster>/apps/` or `flux/`, or in an app's `<cluster>/` folder, reaches only that
   one. A manual run, a
   push with no previous commit, or a file list it cannot read renders both. For a pull request, it reads the
   file list of the PR from the API. The `pull_request.base.sha` of the event is `main` at the time
   that the PR opened, not the merge base, so a diff against it would also hold everything that
   merged since. If no cluster is picked, every later step is skipped and the job passes. Otherwise
   the step checks out the commit with a depth-1 `git fetch`, reads the flate pin from the
   mise-config `cluster.toml` that `.mise/config.toml` includes, and hashes every chart reference
   for the cache key.
2. On a Renovate PR that touches the Frostlink Talos or Kubernetes pins, it checks that the release
   exists (factory.talos.dev, the kubelet and kube-proxy images). Frostlink is one node, so a bump
   to a version that is not out yet must not merge.
3. `actions/cache` restores the flate binary, the flux-schema archive and the chart cache
   (`FLATE_CACHE_DIR`). The key is both tool versions, the picked clusters and the chart hash. A miss falls back to the closest older
   key, so a single chart bump pulls only that chart.
4. It runs `scripts/check-root-lists.sh`. `apps/kustomization.yaml` of each cluster must list every
   namespace folder, and `flux/kustomization.yaml` only `../apps`. The FluxInstance must start at `flux/`. Flux skips a folder that is not
   listed, with no error. Then it runs `flate build all --path kube/clusters/<cluster>` for each picked cluster, one after the
   other, with `FLATE_ALLOW_MISSING_KINDS=Secret` (a Secret that 1Password creates exists only
   live) and `FLATE_DISABLE_CHART_DIGEST_TRACKING=true` (an exact chart version stays cached).
   `FLATE_API_VERSIONS` names the HTTPRoute and APIService versions that the clusters serve, because
   charts otherwise render old ones that have no schema. If
   the binary was not in the cache, it downloads the release and checks its sigstore bundle with
   `cosign verify-blob` against the flate release workflow identity, the same trust that mise
   gets from GitHub attestations. About one render in 200 finds no objects, prints nothing and still
   exits 0 (flate 0.8.3). So an empty render is tried three times, then fails the job. It ends with
   `flate cache gc --max-age 168h`, so the cache does not grow without end.
5. `flux-schema` checks each render against the published Kubernetes and CRD schemas
   (`schemas.fluxoperator.dev`). A wrong type or an unknown field fails the job. The step first turns
   a plain number such as `cpu: 1` into a string, because the API server accepts a number but the
   published schemas do not. It does this only for container requests and limits, `resourceFieldRef`
   divisors in `env`, `emptyDir` size limits and HPA targets. Quote any other quantity, such as the
   storage size of a PVC. `scripts/check-schema-report.py` reads the report. A kind
   with no published schema is not checked, and the log lists each one. But if a Kubernetes or Flux
   kind has no schema, or a schema cannot be read, the job fails. If GitHub or the catalogue is down,
   the job only warns. If the check runs out of time while the catalogue still answers, the job
   fails. The version and its hash are pinned in `render.yaml`, and
   `.renovate/apps/flux-schema.json5` bumps them together.
6. When Frostlink is picked, `scripts/check-frostlink-metrics.py` reads its render. It fails when a rule or
   badge reads a metric that the Frostlink store drops (`observability.md` § Private write path from
   Frostlink).
7. On a pull request, the merge base is rendered too, and `docker manifest inspect` looks up each
   image that only the head has, in any field, argument or env value. An image that the registry says
   does not exist fails the job. The 1Password Connect chart 2.4.4 merged twice (#3845, #3857) with
   images that were never on ghcr.io, and the render passed both times. These are only warnings, so a
   registry problem does not block every merge: an outage, a rate limit that lasts three tries, an
   image that needs a login, a merge base that does not render, and images left after two minutes of
   lookups. Do not use `flate diff images` here: it listed nothing for 36 of 40 real updates.

The job does not use `mise-action` or `actions/checkout`. Even on a cache hit, `mise-action`
restored a 113 MB cache and fetched mise-config twice, which took as long as the render. The flate
version still lives in one place, mise-config, so Renovate bumps it once.

`--path kube/clusters/<cluster>` renders the same documents as a tree with the other cluster
removed, which is what the artifact of the cluster holds (checked on 2026-12-25 with flate 0.8.1).
flate resolves every `spec.path` from the repo root, and from 0.8.1 it runs the `apps`
ArtifactGenerator offline, so this view equals what Flux gets. The render still applies the
per-cluster `valuesFrom` ConfigMaps (`app-structure.md` § Per-cluster values). A full render, not
flate's `--base` changed-only mode, is deliberate: `--base` skips the root layer, so a change under
`kube/base/`, `kube/components/` or an app's `base/` would not be checked everywhere.

Branch protection on `main` requires `Render Clusters / Result (pull_request)` beside
`Kritika / Review`. Forgejo counts a skipped required check as passed, but a check that never
reported stays pending forever. That is why the workflow runs on every pull request with no
`paths:` filter, and why the job name stays `Result`.

This gate matters because `platformAutomerge` is on. Forgejo merges an armed Renovate PR as soon as
the required checks pass. Before the gate, only Kritika was required, so PRs merged while the
render still ran (#3441 on 2026-11-22).

The push render after a squash merge stays. Branch protection does not block an outdated branch,
so the merged tree is not the tree that the PR rendered.

With no `concurrency:` block, Forgejo cancels an older run of the same workflow on a new push to
the same branch or PR by itself. A `cancel-in-progress: false` block turns that off.

---

## `lint` — the workflow files themselves

`.forgejo/workflows/lint.yaml` runs on a pull request that changes a workflow, an action,
`.forgejo/actionlint.yaml` or `zizmor.yml`, or by hand. It runs actionlint and zizmor on the
workflow and action files that the pull request changes. A change to either linter config, or a
manual run, checks every workflow. Both tools use the same flags as their steps in `hk.pkl`, so the
pre-commit hook and CI agree. actionlint reads `.forgejo/actionlint.yaml`, copied from `nightport/containers`.

It exists because Renovate's pin bumps never run the local hooks. It is not a required check.

## Signing is load-bearing

The OCIRepository of `flux-system` sets `verify.provider: cosign` with
`secretRef: cosign-public-key`. Flux rejects an artifact that it cannot verify. So a broken signing
key stops reconciliation in the whole cluster.

- If you push a manual recovery artifact, copy the `path` and `ignore-paths` of the job of that
  cluster in `.forgejo/workflows/oci-push.yaml` exactly
  (`flux push artifact oci://…/<cluster>:<sha> --path=. --ignore-paths='<that list>' …`). Without
  them, the artifact holds the whole repo, `terraform/` included. Then sign it:
  `flux tag artifact --tag main` →
  `cosign sign --yes --tlog-upload=false --use-signing-config=false --key …`. The key is the
  `cosign` item in the `artemis` 1Password vault.
- Signing is offline. Nothing goes to the public Rekor log. cosign v3 rejects
  `--tlog-upload=false` alone, because it conflicts with the default `--use-signing-config`. So you
  need both flags. Every `cosign verify` here passes `--insecure-ignore-tlog`.

`oci-push` pins the public key that Flux trusts in the workflow itself. It does not derive the key
from the private key. So if a run signs with the wrong key, it fails in CI, not without a sign at
reconcile time.

Two keys stay apart:

- The `cosign` key, which Flux trusts. Only this key can sign a cluster artifact. So it is a repo
  secret on `home-infra` alone, and the jobs of both clusters use it.
- The `cosign-release` key, which signs `containers` images. Night Port supplies it through the
  `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` org secrets.

A repo secret overrides an account secret of the same name. That is what makes the split work.
Never set the Flux key at account level.

Secrets are job env. Every step of a job sees the secrets of the job. This is one more reason why
each workflow is a single step that only its own repo can change.

---

## Container builds — `container-release` and `container-pull-request`

Both workflows run on the `buildkit` label with the `ci-toolbox` image. They connect to buildkitd
over mTLS with `docker buildx --driver remote`. No dockerd takes part.

- The job reads the app version directly from the HCL (the default of `variable "VERSION"`). It
  does not use `buildx bake --print`. So reading the version never depends on buildkitd. The tag
  ladder is the same as in the app-versions action: an optional `v`, then one to three numeric
  parts.
- Tags go in through a bake override file, not through `--set`. `--set` takes a single reference.
  It reads a comma-joined list as one tag that is not valid. The HCL declares an empty
  `docker-metadata-action` target for `image` to inherit.
- Bake `image-all`, never `image`. `image-all` carries the platform list. `image` alone builds only
  the native platform of the builder. One bake run pushes a single index to each registry that
  gets the build. So those registries get the same digest, and there is nothing to merge.
- Forgejo gets every release build. apoci (`registry.dcunha.io`) gets a build only when its
  version tag is not on apoci yet. apoci federates every push to its peers, so a rebuild of a
  version stays on Forgejo. Before the bake, the job runs
  `docker buildx imagetools inspect registry.dcunha.io/exikle/<app>:<version>`. If the lookup
  fails for any reason, the job treats the version as new and pushes to apoci. A `:sandbox` build
  goes to Forgejo only.
- A pull request publishes nothing (`output=type=cacheonly`, `cache-to=type=inline`). It cannot
  write to either registry. It cannot poison the cache that the release path reads back.
- No scheduled rebuild runs. `containers` removed its weekly rebuild in `85cf294`, because
  Renovate now tracks the digests of the upstream base images. The shared workflow still has a
  `schedule` branch that rebuilds every app with `--no-cache --pull`, but nothing reaches it.
  Forgejo reports a cron run as `push`, so the check for `schedule` never matches.
- To rebuild one app without the cache, run a `workflow_dispatch` with `no-cache`. A cached build
  replays old `apk add` layers, because base images sit on tags that change.
- Signing covers only the index digest, on each registry that got the push. Nothing verifies
  per-platform digests. So `--recursive` adds signatures that nobody reads.
- Lint runs on the default image, not on `ci-toolbox`, because zizmor has no musl build. Tools come
  from `.mise/config.toml` through `mise-action` with its cache. These are the same pins as
  `mise run lint`.

Validation and release share one buildkitd on purpose. This includes its `RUN --mount=type=cache`
mounts, which `cacheonly` does not isolate. Pull requests on `containers` come only from the owner
and from Renovate. If the repo starts to take pull requests from other people, look at this again.

---

## buildkit — the remote builder, and why its security context is loose

### Two boundaries, not one

Two things guard port 1234: mTLS, and the NetworkPolicy inline in `buildkit/artemis/helmrelease.yaml`
(`networkpolicies:`). Keep both. Neither one replaces the other.

- mTLS: `--tlscacert` makes a client certificate mandatory. `internal-ca-issuer` issues both certs.
  The SAN of the server cert is `buildkit.forgejo.svc.cluster.local`. A job must dial that name,
  or the handshake fails on hostname verification. The client cert reaches jobs only through the
  podspec of the `buildkit` runner label. That podspec mounts the `buildkit-client-cert` Secret at
  `/buildkit-certs`.
- NetworkPolicy: Ingress to 1234 is allowed only from pods in `forgejo` that carry the label
  `app.kubernetes.io/managed-by: forgejo-runner`. The k8s plugin puts that label on every job pod.

The label was never a credential. Anything that can create a pod in `forgejo` can carry it. The
client cert closes that gap. `usages` keeps the two certs apart. The server cert has only
`server auth`, and the client cert has only `client auth`. One risk remains. Any other cert from
that CA with a clientAuth EKU also authenticates. To mint one, you need RBAC to create a
`Certificate`. That is a much higher bar than to create a pod in `forgejo`, so the team accepted
the risk.

> Not closed by any of this: the Role `forgejo-runner` (from the chart, not from git) carries
> `pods/exec: create` on every pod in `forgejo`, `buildkit-0` included. An exec goes around the
> NetworkPolicy and the TLS listener.

### Settings that look wrong but are not

| Setting                                                                                                              | Why                                                                                                                                                                                                                                                            |
| -------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `container.apparmor.security.beta.kubernetes.io/buildkitd: unconfined` (annotation, not the `appArmorProfile` field) | Rootless buildkitd unshares user namespaces. The default AppArmor profile denies that. app-template rejects the `appArmorProfile` securityContext field, so the annotation is the only route.                                                                  |
| `--oci-worker-no-process-sandbox`                                                                                    | Rootless without `privileged` must skip the process sandbox. The pod itself is the isolation boundary.                                                                                                                                                         |
| `allowPrivilegeEscalation: true`, `capabilities.add: [SETUID, SETGID]`                                               | rootlesskit maps UIDs through `newuidmap`/`newgidmap`, which are setuid binaries. If you set `allowPrivilegeEscalation: false`, the kernel denies the exec. If you drop SETUID/SETGID from the bounding set, the kernel cannot honour their file capabilities. |
| `readOnlyRootFilesystem: false`                                                                                      | buildkitd writes worker state and snapshots to the root filesystem.                                                                                                                                                                                            |
| liveness/readiness `buildctl --addr unix:///run/user/1000/buildkitd.sock debug workers`                              | `--addr` is repeatable. buildkitd serves a unix socket beside the TCP listener only so that the probe has an address it can reach. A probe on `tcp://localhost:1234` needs a client cert, because TLS applies there.                                           |

---

## Workflow shape — what costs time

These numbers were measured on this runner on 2026-10-15 and 2026-10-27. Issue #2807 has the
original test harness.

| Cost                                   | Plain runner (k8s plugin) |
| -------------------------------------- | ------------------------- |
| Pod start-up per job                   | ~6-10s (image cached)     |
| Each extra step in a job               | ~4s                       |
| Each extra job (chained with `needs:`) | +12-15s                   |

- Cut jobs first, then steps. A job is a pod. Split work into jobs only when each part does more
  than ~15s of real work in parallel.
- Put tools into the job image. Do not install them at run time. `ci-toolbox` carries git, jq, yq,
  python3, curl, flux, cosign, docker and buildx. `apk add` costs ~5s a job, and a download from
  GitHub can fail. The only exceptions are flate and flux-schema in `render` (§ `render`): they
  are cached, so each downloads only when the cache does not hold the pinned version.
- Shared logic for small jobs lives in `ci-toolbox` (`run: ci <command>`). You can test it locally
  with `podman run … ci <command> --dry-run`.
- The vulnerability scan is one job for every app. The grype database is a download of ~4 minutes,
  and a matrix fetched it once per app.

---

## Multi-arch builds (linux/amd64 + linux/arm64)

Every app in `nightport/containers` builds for both architectures. So its image runs on Artemis
(amd64) and on Frostlink (arm64). The build never emulates the target architecture, because it
cannot here:

- The Talos kernel has no `binfmt_misc` at all (not a module, not built in). So no node can
  register QEMU user-mode emulation. `buildkit` offers only `linux/amd64` and `linux/386`.
- `kata-qemu` pods fail with `Unsupported network interface: netkit`. Cilium runs the netkit
  datapath, and Kata does not support it.

So each Dockerfile does all of its work on `$BUILDPLATFORM`. It only assembles the target
architecture:

- Go: Cross-compile with `GOOS="${TARGETOS}" GOARCH="${TARGETARCH}"` and `CGO_ENABLED=0`. If the
  app needs cgo, use `xx-go`.
- Static binaries from upstream images: `COPY --from=<image@digest>` in the final stage picks the
  variant for the target platform and runs nothing. `ci-toolbox` gets flux, cosign, docker and
  buildx this way.
- The runtime filesystem: From an amd64 container, install the alpine packages of the target
  architecture into an empty root. Then `COPY` that root into `FROM scratch`.
  `apps/ci-toolbox/Dockerfile` is the reference shape. It handles three things that are not
  obvious:
    - An amd64 alpine image trusts only amd64 index signatures. Install `alpine-keys`, and copy
      `/usr/share/apk/keys/<arch>/*.pub` into the new root. If you do not, apk rejects the index
      as UNTRUSTED.
    - It uses `--no-scripts`, because package post-install scripts are target-arch binaries.
    - The busybox applet symlinks usually come from such a script. The Dockerfile makes them again
      from `busybox --list-full` of the build-arch busybox. The applet list is the same.
- Never `RUN` a target-arch binary in a Dockerfile. If an app ever needs that, it needs a native
  arm64 builder, not emulation. Frostlink is the only arm64 machine.

To add arm64 to an app, do these steps:

1. Add `"linux/arm64"` to `image-all` in the `docker-bake.hcl` of the app.
2. Change the final stage to the rootfs shape.
3. Test it locally with
   `podman build --platform linux/arm64 --ignorefile include/.dockerignore apps/<app>`.

Anything that the image needs at build time must be under `scripts/`, `defaults/` or
`entrypoint.sh`. The shared `.dockerignore` excludes everything else.

## Known ceiling: Multus

Cluster-wide `FailedCreatePodSandBox` retries take most of the run time. Each retry costs ~17–21s.
A single unlucky pod can lose more time than every optimization above saves. The team tested two
likely fixes, and both were wrong. Issue #1956 has the evidence and the lead that is left. Read
that issue before you form a new theory.
