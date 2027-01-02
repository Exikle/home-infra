# Reference: Flux Patterns — home-infra

## Core Workflow

Test live before a change reaches `main`, because `main` goes directly to production. The sequence,
and the `suspend-ks`, `resume-ks`, `test-ks` and `land` tasks that run it, are in
`.agents/instructions/commit-style.md` § The sequence and `tooling.md` § mise tasks. This file
does not restate them. Those files win.

These points are specific to how Flux behaves:

- `FluxInstance/flux` generates the root (`flux-system`). A bare `flux suspend` on the root does
  not hold, because flux-operator drops `spec.suspend` on its next reconcile. `suspend-ks` on the
  root pauses the FluxInstance first (`fluxcd.controlplane.io/reconcile=disabled`). `resume-ks`
  unpauses it only after the root is resumed. While the FluxInstance is paused, flux-operator does
  nothing at all. It does no Flux upgrades and no drift correction. Do not leave the root
  suspended.
- A child stays suspended while the root and `base` run, because their manifests do not set
  `spec.suspend`. So a test suspends only its own Kustomization.
- `resume-ks` refuses to wake a child while the root or its owner is still suspended, and `land`
  first waits until the root and `base` applied the new artifact. Otherwise the child
  reconciles its OLD spec and writes stale values straight back. That once regrew 13 PVCs, and
  `allowVolumeExpansion` made the growth one-way.
- `mise run //kube/clusters/artemis:diff-ks <ns> <ks>` is read-only and safe to run at any time.
  It renders locally and runs `kubectl diff --server-side`, so you see only real drift. For the
  root, it renders through `flux build` against the live root, because flate cannot see the root.
  Exit 0 means no differences. Exit 1 means differences or a failed render. Read the last line to
  tell them apart. The exit code does not.

Other force-sync targets:

```bash
mise run //kube/clusters/artemis:sync-flux hr                   # all HelmReleases
mise run //kube/clusters/artemis:sync-flux ks                   # all Kustomizations
mise run //kube/clusters/artemis:sync-flux es                   # all ExternalSecrets
mise run //kube/clusters/artemis:sync-flux ocirepo flux-system  # the one source that carries the repo
```

Name the resource in `sync-flux ocirepo`. The bare form annotates every OCIRepository in the
cluster (`kubectl get ocirepository -A --no-headers | wc -l`). There is no `GitRepository` to sync.
The Flux source is an OCIRepository that CI builds.
`mise run //kube/clusters/artemis:sync-flux gitrepo` has no live target.

An annotation does not make CI finish faster. If the `Push OCI Artifact` run is not green, the
source resolves the same pre-commit artifact again and reports success. The webhook below usually
moves the artifact by itself, a few seconds after the run finishes. Look at the artifact before you
use `sync-flux`.

## A stuck controller still says Ready

If a request inside a Flux controller never returns, the object keeps its last `Ready=True` and gets
no updates. On 2026-12-29 the source-controller of Frostlink waited almost five hours on one request
to `registry.frostlink.dev`, so no change on `main` reached the cluster. `sync-flux` does not help,
because the worker for that object is still busy.

The alert `FluxReconcileStuck` fires when `workqueue_longest_running_processor_seconds` stays above
10 minutes. It leaves out Kustomizations and HelmReleases, because their health checks can normally
take up to an hour. The value is the age of the oldest reconcile that still runs, so it does not name
the object. The alert text gives the cluster, the kind of object, and the pod of the controller to
restart. For the case above that was:

```bash
kubectl --context frostlink rollout restart -n flux-system deploy/source-controller
```

Then check that the `flux-system` OCIRepository carries the newest commit that changed the cluster,
and that the `flux-system` and `base` Kustomizations applied that artifact (`landing.md`).

## The webhook that makes a merge reconcile — and the port that silently swallows it

Flux polling does not carry a push to the cluster. After the `oci-push` workflow pushes the
artifact, it pings a notification-controller `Receiver`. That ping starts the reconcile. Without
the ping, every merge waits for the 1m poll of source-controller.

notification-controller serves two HTTP servers on two ports. The wrong one accepts everything.

| Service                   | Pod port | What it is                        | `GET /` | `GET /hook/<path>` |
| ------------------------- | -------- | --------------------------------- | ------- | ------------------ |
| `notification-controller` | 9090     | event server (alerts in)          | 400     | 400                |
| `webhook-receiver`        | 9292     | Receiver server, the one you want | 404     | 400                |

The Receiver server is the one you want. The event server answers 400 to every GET and accepts any
POST with a 202. A route that points at the event server looks healthy, but it never starts a
reconcile.

Keep these points in mind:

- The HTTPRoute backend must be `webhook-receiver`, not `notification-controller`.
- The gatus condition is `[STATUS] == 404`. This is the better assertion. Only the Receiver server
  gives a 404 on `/`. The _wrong_ server returns 400.
- A successful hook POST returns HTTP 200, not 202. The ping is the `flux-notify` step of the
  reusable workflow `nightport/forgejo-workflows/.forgejo/workflows/oci-push.yaml`, not a file in this
  repo. Its accept-list is `200, 202, 429`. It was `202, 429` before. That list matched the
  behaviour of the event server and scored a working webhook as a failure.
- `flux-notify` sets `onError: continue`, so a broken ping never fails the build. This is
  deliberate, because the artifact is already pushed. But the step cannot alert you. Make sure that
  the webhook works by its effect, not by the step.

The only proof that the webhook works is a `lastHandledReconcileAt` that moves without a manual
sync:

```bash
kubectl get ocirepository -n flux-system flux-system \
  -o jsonpath='{.status.lastHandledReconcileAt}'
```

Compare the value with the timestamp of the notify step in the run log. `✔ applied revision` proves
nothing. That message comes from the poll, which works with or without the webhook.

---

## Stuck HelmRelease

Use the mise tasks. They name the cluster in their path. The order is the same as in
`.agents/skills/fix-flux/SKILL.md`:

1. Retry the release: `mise run //kube/clusters/<cluster>:unstick-hr <namespace> <app>`. The task
   forces a one-off install or upgrade and resets the failure count.
2. If the release is still stuck, ask the user. Do not continue without the user's go-ahead.
3. With the go-ahead, run
   `mise run --yes //kube/clusters/<cluster>:reset-hr <namespace> <app>`. The task deletes the Helm
   release history and reinstalls. Rollback to earlier revisions is lost.

Never delete the Helm release Secrets by hand. `reset-hr` is the only route.

## Key Rules

- Set `prune: false` on the `flux-instance` Kustomization. Never prune Flux itself. A few other
  Kustomizations also set it. `grep -rln 'prune: false' kube` lists them.
- Add a `dependsOn` only when the Kustomization creates objects of a CRD that the other
  Kustomization installs. Example: an app that applies a CR depends on the
  Kustomization that installs its CRD. Do not add one for order at run time, such as a database, a secret store
  or another app. The pod retries until its dependency is up, and Flux retries a failed apply. CRDs
  that bootstrap installs (`kube/clusters/<cluster>/bootstrap/helmfile.d/00-crds.yaml`) need no
  `dependsOn`. One exception is deliberate: Frostlink `flux-instance` depends on `apoci` and
  `envoy-gateway`, so that a rebuild does not switch to `registry.frostlink.dev` before that
  registry serves (`oci-rebuild.md`).
- `interval: 1h` is the standard in `ks.yaml`. `grep -h 'interval:' kube/clusters/artemis/apps/*/*/ks.yaml | sort | uniq -c`
  shows the exceptions.
- The child-defaults patch injects `retryInterval: 1m` and wins over a value in the child
  (§ Defaults). Do not set `retryInterval` in a `ks.yaml`.

The live source of truth is `FluxInstance/flux` in `flux-system`. It syncs `kind: OCIRepository`
from `oci://registry.dcunha.io/exikle/artemis`. To read the controller versions, run
`kubectl get deploy -n flux-system -o jsonpath='{range .items[*]}{.metadata.name} {.spec.template.spec.containers[0].image}{"\n"}{end}'`.

## Cross-Namespace Kustomization Gotchas

Kustomizations live in their target namespace (for example `observability` or `media`). They are
NOT always in `flux-system`.

An app Kustomization reads the `ExternalArtifact` of its own app folder, and the
`ArtifactGenerator` puts that artifact in the same namespace (`app-structure.md` § Per-app
artifacts). So `sourceRef` has no `namespace`. A cross-namespace `dependsOn` entry still needs
one:

```yaml
spec:
    sourceRef:
        kind: ExternalArtifact
        name: <app folder name>
    dependsOn:
        - name: miroir
          namespace: miroir-system
```

If a `dependsOn` entry omits `namespace`, it resolves to the namespace of the child, and the
reconciliation fails with a silent "not found". A Kustomization that reads the `flux-system`
OCIRepository (the root, and the Kustomizations that a component or a ResourceSet generates) must
set `sourceRef.namespace: flux-system` for the same reason.

| Field            | Correct            | Wrong                                                                                                                                          |
| ---------------- | ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `sourceRef.kind` | `ExternalArtifact` | `GitRepository`, or `OCIRepository` in an app `ks.yaml`. `grep -L 'kind: ExternalArtifact' kube/clusters/*/apps/*/*/ks.yaml` must list nothing |

The only live `kind: GitRepository` in the repo is
`kube/components/alerts/alertmanager/alert.yaml`. There it is a notification `eventSource`
selector. It has no relation to Kustomization sources.

## CRD Timing Race

A Kustomization can deploy a HelmRelease that installs CRDs. It can also deploy resources that
need those CRDs (for example `AlertmanagerConfig` or `Probe`). Flux then applies everything at
once, before Helm runs.

Symptom: The HelmRelease shows healthy, but the expected CRs are missing.

Fix: After the HelmRelease is healthy, force-sync the affected Kustomization:

```bash
mise run //kube/clusters/artemis:sync-flux ks <name>
```

## The root Kustomization overwrites every child's `spec.patches`

The FluxInstance (`kube/base/flux-system/flux-instance/app/helmrelease.yaml`, shared by both
clusters) patches the root `flux-system` Kustomization. The root syncs
`./kube/clusters/<cluster>/flux`, which lists `../apps`. The patch is a `patches:` block that targets
`kustomize.toolkit.fluxcd.io/Kustomization` with `metadata.name: _`. That target matches every
child `ks.yaml` in the repo. The patch sets `deletionPolicy`, `retryInterval`, and a nested
`spec.patches`. The nested `spec.patches` applies the HelmRelease install, upgrade, and rollback
defaults.

The patch sets `spec.patches` as a whole. If you write a `patches:` block into the `ks.yaml` of an
app, the root silently replaces it. There is no error and no warning. A plain `flate build ks`
misses the generated root. The `render-ks` task recreates that parent from the worktree's
FluxInstance patch, so `diff-ks` and `test-ks` render the same defaults as Flux.

Put per-app kustomize overrides in the `app/kustomization.yaml` of the app. The kustomize build of
the child evaluates `patches:` there, and the parent does not touch it. The one exception is a
HelmRelease field that the defaults set (§ Defaults). Do not add `spec.patches` to a `ks.yaml`.

## Controller flags

The same FluxInstance HelmRelease sets the controller flags in `instance.kustomize.patches`. There
is one args patch per controller, so each controller's flags are in one place. Each flag appears
once per controller. The only extra flag is the `--feature-gates=ExternalArtifact=true` that Flux
adds itself. Repeated `--feature-gates` flags do add up, but one combined flag is easier to read.
A shared patch sets the 2Gi `manager` memory limit on helm-, kustomize- and source-controller.

| Flag                                                                                 | Controllers                      | Why                                                                                                                                                                                |
| ------------------------------------------------------------------------------------ | -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--concurrent=10` (`20` on kustomize-controller)                                     | helm, kustomize, source          | More parallel reconciles than the defaults (4, 4 and 2). kustomize-controller has the most objects, so it gets the most workers.                                                   |
| `--requeue-dependency=5s`                                                            | helm, kustomize, source          | A child whose `dependsOn` is not Ready retries after 5s, not 30s, so a chain of Kustomizations settles faster.                                                                     |
| `--interval-jitter-percentage=25`                                                    | helm, kustomize, source, watcher | Spreads reconciles that share an interval, so they do not all fire at once after a restart or a mass resume. It helps Frostlink, one node, the most. Default 5, must be below 100. |
| `--watch-configs-label-selector=owner!=helm`                                         | helm, kustomize                  | Watches the ConfigMaps and Secrets that releases read, but skips Helm's own release Secrets.                                                                                       |
| `CancelHealthCheckOnNewRevision`                                                     | helm, kustomize                  | A new revision cancels a health check that is still waiting, so a fix to a broken release lands at once, not after the timeout. Off by default on helm-controller.                 |
| `OOMWatch`, `--oom-watch-memory-threshold=95`, `--oom-watch-interval=500ms`          | helm                             | helm-controller shuts itself down cleanly near its memory limit instead of being OOM-killed in the middle of an upgrade.                                                           |
| `DisableChartDigestTracking`                                                         | helm                             | An OCI chart whose digest changes but whose version stays the same does not trigger an upgrade.                                                                                    |
| `--helm-cache-max-size=10`, `--helm-cache-ttl=60m`, `--helm-cache-purge-interval=5m` | source                           | Caches Helm repository indexes in memory instead of reloading them for each chart.                                                                                                 |
| `CacheSecretsAndConfigMaps`                                                          | source                           | Reads Secrets and ConfigMaps from the informer cache, not straight from the API server.                                                                                            |

kustomize-controller also gets an in-memory `temp` volume, so builds do not touch the disk.

Check that a new flag exists in the running controller version before you add it. An unknown flag
crash-loops the controller. Read the version with the command in § Key Rules, then look for the
flag in the controller's `main.go` at that tag.

## Defaults

Every Flux Kustomization and HelmRelease on both clusters gets the same defaults from a
Kustomization `spec.patches` entry. The body lives in two places, because neither one reaches
the other's Kustomizations (`app-structure.md` § Shared apps):

- `kube/components/flux-defaults/kustomization.yaml` patches the Kustomizations that `base`
  applies.
- the root patch in `kube/base/flux-system/flux-instance/app/helmrelease.yaml` patches every
  other Kustomization (those without the label `home-infra/flux-defaults: from-component`).

The hk step `flux-defaults` (`scripts/check-flux-defaults.py`) fails when the two bodies or
targets differ. Change both in the same commit.

What they set, and why:

| Field                                                  | Value                                      | Why                                                                                   |
| ------------------------------------------------------ | ------------------------------------------ | ------------------------------------------------------------------------------------- |
| Kustomization `deletionPolicy`                         | `Orphan`                                   | Removing a Kustomization deletes none of its objects. Set for the `kube/` move.       |
| Kustomization `commonMetadata`                         | `prune: disabled` annotation               | Flux keeps what an app's files stop listing. Set for the `kube/` move.                |
| Kustomization `retryInterval`                          | `1m`                                       | A failed apply retries soon, not after the full `interval`.                           |
| `install.strategy` / `upgrade.strategy`                | `RetryOnFailure` / `RemediateOnFailure`    | A failed install retries as an upgrade. A failed upgrade rolls back.                  |
| `upgrade.remediation`                                  | `retries: 2`, `remediateLastFailure: true` | Two retries, then back to the last good release.                                      |
| `install.crds` / `upgrade.crds`                        | `CreateReplace`                            | Chart CRDs update with the chart. The Flux default `Create` never updates them.       |
| `upgrade.cleanupOnFail` / `rollback.cleanupOnFail`     | `true`                                     | A failed upgrade deletes the new objects it made.                                     |
| `rollback.recreate`                                    | `true`                                     | No effect since Flux v2.8 (HelmRelease docs). Kept until the field is removed.        |
| `install.serverSideApply`                              | `true`                                     | The helm-controller default, set so the choice is visible.                            |
| `upgrade.serverSideApply` / `rollback.serverSideApply` | `enabled`                                  | The default `auto` keeps a release on client-side apply if it was installed that way. |
| `driftDetection.mode`                                  | `enabled`                                  | Helm puts back any live change to a field the chart sets.                             |

The `prune: disabled` annotation covers only what a Kustomization applies itself. Helm still deletes
what a chart stops making, and a ResourceSet still deletes what it stops making (for example an
`external-endpoints` route). `scripts/check-flux-defaults.py` fails if the protection goes missing.

`install.remediation` is not set: it applies only with the `RemediateOnFailure` install strategy,
and the defaults use `RetryOnFailure`. The `install.remediation.retries` that apps used to set
(siren had `-1`) did nothing for that reason.

Drift detection compares the live object against the chart with a server-side dry-run, and it
only runs while the release is in sync. The shared `driftDetection.ignore` list skips fields that
a controller owns on purpose:

- `/spec/replicas` on Deployment and StatefulSet: the zeroscaler HPAs (Artemis), and
  `scale-workload`.
- `/spec/suspend` on CronJob: a suspended job stays suspended.
- `/webhooks` on Mutating/ValidatingWebhookConfiguration: cert-manager cainjector, CNPG,
  external-secrets, kopiur, tuppr and envoy-gateway write the `caBundle` into charts' webhooks.

A field that nobody else owns gets reverted to the chart. That includes a hand edit with
`kubectl edit`, `kubectl set` or Freelens: put the change in git instead. `kubectl rollout
restart` and Reloader only touch the pod template annotations, and the chart does not set those,
so drift detection leaves them alone. To list who else owns fields on Helm objects, read
`metadata.managedFields` (`kubectl get <kind> -A -l app.kubernetes.io/managed-by=Helm
--show-managed-fields -o json`).

Precedence: the defaults patch is a strategic merge applied by kustomize-controller after it
builds the child. A field set in both the patch and an app's HelmRelease ends up with the patch
value. A field only the app sets survives. So an app cannot override a default from its
`helmrelease.yaml`, or from a patch in its `app/kustomization.yaml`, because that patch is part of
the build. Only fields the patch does not touch are real per-app settings. The ones in use today:

- `miroir` `upgrade.timeout: 20m` and `rollback.timeout: 20m`: the agent DaemonSet rolls one pod
  at a time, and six nodes do not finish inside Helm's default 5m. A rollback does not use the
  upgrade timeout, so it needs its own.
- Frostlink `gatus-sidecar` `upgrade.force: true`: its `Recreate` strategy needs a forced
  upgrade (#25).

To list them, run `rg -l '^\s{2}(install|upgrade|rollback):' kube --glob helmrelease.yaml`.
Do not restate a default in an app: it changes nothing and misleads the reader. An app that
needs a different value for a default field needs a change to the defaults for everyone, or its own
entry in the defaults. Add the entry to the nested `spec.patches` list in both files above, after
the shared entry, with the HelmRelease name in `target.name`. The later entry wins. It matches
every HelmRelease with that name, on both clusters.

## kopiur CRs stall `wait: true` health checks

Older kopiur wrote `status.observedGeneration` on a `SnapshotSchedule` at its first reconcile and
never again. After an edit to the spec of the schedule, the object stayed at
`generation != observedGeneration` for good. kstatus reads that as `InProgress`. A Kustomization
with `wait: true` then hung on health checks for the full timeout, in every cycle, with no end.
While it was stuck on a stale revision, it silently applied old configuration again over a change.

On the kopiur version that runs now, every `SnapshotSchedule` shows `observedGeneration` equal to
`generation`, also after edits. Nobody recorded a test that proves the fix. Until one does, keep
the rule below.

- `healthCheckExprs` does not help. Flux evaluates the generation precondition _before_ the CEL
  expressions, so the stale field still wins.
- Fix: Drop `wait: true`, and gate on the HelmRelease through explicit `spec.healthChecks`. That
  is what "the app is up" really means.
- `Restore`: see `kopiur.md`, which wins. Delete and recreate it. Never edit it, and never give it
  an `ssa:` annotation.
- Diagnostic: Run `kubectl get snapshotschedule -A -o json` and compare `.metadata.generation` with
  `.status.observedGeneration`.

## Decode a base64 1Password field per-field, not item-wide

`decodingStrategy: Base64` on a `dataFrom.extract` applies to every field in the item. If only one
field is stored encoded, use `| b64dec` in the target template instead. The `cosign` item of
`flux-webhook` is the live example. `cosign.pub` is base64, but `COSIGN_PASSWORD` next to it is
plain text. An item-wide strategy corrupts it.

## Common Anti-Patterns

The general anti-patterns are in `cluster-conventions.md` § Common Mistakes — Quick Reference,
which wins. The one that is specific to Flux:

- `spec.patches` in the `ks.yaml` of an app. The root Kustomization overwrites it. See above.

## Frostlink

Everything above applies to Frostlink too. Use its own tasks
(`mise run //kube/clusters/frostlink:<task>`) and `--context frostlink` on `kubectl` and `flux`.
This section lists only the differences.

- Source. `FluxInstance/flux` syncs `kind: OCIRepository` from
  `oci://registry.frostlink.dev/exikle/frostlink` at `interval: 1m`. CI builds and pushes it.
  `kubectl get gitrepository -A --context frostlink` returns nothing. So
  `mise run //kube/clusters/frostlink:sync-flux gitrepo` does nothing, but it looks as though it
  worked. Versions: `kubectl get fluxinstance flux -n flux-system --context frostlink -o jsonpath='{.status.components}'`.
- Do not sync before CI rebuilds the artifact. A sync before that resolves the pre-commit artifact
  again and reverts what you landed. To make sure that the artifact carries your commit, use the
  command in `.agents/instructions/commit-style.md` § Frostlink. That file wins. The same rule
  holds during a rebuild (`oci-rebuild.md`).
- `prune: false` is set on a few Kustomizations (`grep -rln 'prune: false' kube/clusters/frostlink`).
  During the `kube/` move, no other Kustomization prunes either (§ Defaults). Some infrastructure `ks.yaml` files use `interval: 30m`
  (`grep -rh 'interval:' kube/clusters/frostlink/apps/*/*/ks.yaml | sort | uniq -c`).
  A few children override the injected `retryInterval: 1m` on purpose.
- Root patch. Frostlink uses the same FluxInstance as Artemis,
  `kube/base/flux-system/flux-instance/app/helmrelease.yaml`. Only the sync URL and path come
  from `kube/clusters/frostlink/apps/flux-system/flux-instance/app/values.yaml`. The
  `spec.patches` rule above applies unchanged.
- kopiur `wait: true` stall. On Frostlink, `fediverse/apoci`, `fediverse/gotosocial` and
  `matrix/continuwuity` dropped `wait: true` and gate on the HelmRelease. `Restore` can stall the
  same way (`openebs-zfs.md` § No `ssa:` annotation). Diagnostic:
  `kubectl get snapshotschedule -A -o json --context frostlink`.
- You cannot test `ks.yaml` changes locally. `apply-ks <ns> <ks>` applies the app path, not the
  Kustomization CR. A running root reverts a patched live CR. A push is the only proven test, so
  plan to make sure of the result after the push.
