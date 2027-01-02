---
paths:
    - "kube/apps/**"
    - "kube/components/**"
    - "kube/clusters/*/apps/**"
    - "kube/clusters/*/flux/**"
---

# Cluster Conventions — home-infra

These rules cover both clusters. A rule for one cluster only carries a label. `frostlink.md`
holds the differences of Frostlink, and it wins on `kube/apps/*/*/frostlink/**` and
`kube/clusters/frostlink/{apps,flux}/**`.
`AGENTS.md` § Layout says where apps and lists live.

## App Directory Structure

An app is one folder, `kube/apps/<ns>/<app>/`, directly under its namespace, with no grouping
directory between them. It holds `ks.yaml`, `base/` if the clusters share something, and one folder
for each cluster that runs it. The `ks.yaml` can hold several Flux Kustomization documents, one per
sub-directory of the cluster folder. List the `ks.yaml` in alphabetical position in
`kube/clusters/<cluster>/apps/<ns>/kustomization.yaml` of each cluster that runs the app. The `spec.path` is
`./kube/apps/<ns>/<app>/${CLUSTER}` if both clusters use the same `ks.yaml`, else
`./kube/apps/<ns>/<app>/<cluster>` with the name of the cluster. If the clusters need different Flux
settings, each cluster folder can hold its own `ks.yaml` instead, as `coredns` does. `app-structure.md` has the canonical
shapes and § Shared apps, and it wins.

Kustomization names are `<app>-<component>`. When the components are one product,
`commonMetadata.labels.app.kubernetes.io/name` is the app, not the component. Label the
component only where the components are separate deployables (for example `vm-operator` and
`vm-single` in `observability/victoria`, which do not follow `<app>-<component>`).

An operator that serves the whole cluster gets its own `*-system` namespace. An operator whose
operand lives in the same namespace is a sub-directory of the operand's app directory, not a
sibling app.

Keep the resource files flat in the leaf directory, one kind per file (`yaml-conventions.md`
wins), and list them alphabetically. There is no `rbac/`, `monitoring/` or `network/`
sub-directory. An app-template app defines its `HTTPRoute` inline, under `route.app:` in its values. An app with no app-template
HelmRelease uses a standalone `httproute.yaml` (for example `flux-webhook` and
`cortex/agentgateway`).

## Helm / app-template

- Chart: `oci://ghcr.io/bjw-s-labs/helm/app-template` (`-labs`, not `-bjw-s`). For the tag, use
  the command in `AGENTS.md` § Writing docs.
- A new or changed HelmRelease sets its chart inline: `spec.chart.kind: OCIRepository`, with
  `url`, `ref.tag` and `layerSelector` under `spec.chart.spec`. It has no `ocirepository.yaml`.
  Flux creates the OCIRepository as `<namespace>-<name>`.
- OCIRepository API: `source.toolkit.fluxcd.io/v1`, not `v1beta2`. Flux Kustomization API:
  `kustomize.toolkit.fluxcd.io/v1`, not `v1beta2`.
- Reloader: the `reloader.stakater.com/auto: "true"` annotation on the controller.
- Default pod security context: `runAsNonRoot: true`, `runAsUser: 1000`, `runAsGroup: 1000`,
  `fsGroupChangePolicy: OnRootMismatch`.
- Container security: `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`,
  `capabilities: {drop: ["ALL"]}`.
- (Artemis) PVC: a StatefulSet `volumeClaimTemplates` entry when the app uses the kopiur
  component (`kopiur.md` § Backing up an app).
- (Artemis) The NFS media mount (server, path, mount point) is in `storage.md`.

## Secrets

- The store is `ClusterSecretStore: onepassword-connect`, not `onepassword` or
  `1password-connect` (`AGENTS.md` rule 3).
- ExternalSecret API: `external-secrets.io/v1`, not `v1beta1`.
- app-template apps define their ExternalSecret inline, under `values.externalSecrets.<id>` in
  `helmrelease.yaml`. A standalone `externalsecret.yaml` is only for a chart that is not
  app-template, or for a Secret that something reads before the HelmRelease exists (for example
  `postBuild.substituteFrom`).
- `dataFrom.extract.key: <1password-item-name>` pulls all fields of the item.
- Template field names must match the 1Password field names exactly. A mismatch gives an empty
  secret with no error.
- A random value that only the app uses (a session or signing key) can come from the shared
  `ClusterGenerator` `password32` or `password64` (alphanumeric) instead of a 1Password item:
  `dataFrom[].sourceRef.generatorRef` with `kind: ClusterGenerator` and
  `refreshPolicy: CreatedOnce`. The value lives only in the cluster and changes if the Secret is
  lost, so encryption keys and anything shared outside the cluster stay in 1Password. Switching
  an existing ExternalSecret keeps the old value until the Secret is deleted.
  `kube/components/postgres` keeps its own namespaced `Password`.

## Deployment Philosophy (Artemis)

New apps use the shared data layer in the `database` namespace. Frostlink also shares one, wired
differently (`frostlink.md` § Database and cache).

| Need                  | Approach                                                                                          |
| --------------------- | ------------------------------------------------------------------------------------------------- |
| Relational DB         | Shared CNPG cluster via `postgres-19-rw` (add `kube/components/postgres` + an `APP` substitution) |
| Redis / queue / cache | Shared Dragonfly at `dragonfly.database.svc.cluster.local:6379`, no auth, no persistence          |
| Multi-component apps  | Separate Kustomizations (for example Immich: app / microservices / machine-learning)              |

`postgres-dragonfly.md` has the onboarding steps, the three DSN keys and the per-driver gotchas.
Before you assume that an app needs its own instance, check what the shared cluster offers:
`SELECT name, default_version FROM pg_available_extensions`. A per-app CNPG cluster or sidecar
Redis needs a specific reason, stated in the commit. An app that supports SQLite can keep it.

## Common Mistakes — Quick Reference

Rows marked (Artemis) do not hold on Frostlink (`frostlink.md` § Common mistakes).

| Pattern                            | Correct                                              | Wrong                                                               |
| ---------------------------------- | ---------------------------------------------------- | ------------------------------------------------------------------- |
| Gateway, internal (Artemis)        | `internal-gateway`                                   | `internal`, `envoy-internal`                                        |
| Gateway, public (Artemis)          | `edge-gateway`                                       | `external-gateway` (exists, takes no new routes), `edge`, `towonel` |
| Gateway namespace                  | `network`                                            | `default`, `networking`                                             |
| Route gateway attachment (Artemis) | exactly one of internal/edge                         | one route on two gateways                                           |
| Container image tag                | `v1.0.0@sha256:abc...`                               | `latest`, bare `v1.0.0`                                             |
| OCIRepository chart tag            | bare version `2.5.0` (no SHA)                        | SHA-pinned                                                          |
| Timezone                           | do not set `TZ`, k8tz handles it                     | `TZ: America/Toronto`                                               |
| Sonarr/Radarr/Prowlarr probe path  | `/ping`. Other apps have their own path, so check it | `/`, `/health`                                                      |

## GPU Workloads (Artemis)

The allocation mechanism follows the card, not the app. DRA claims serve the Arc A380 and the HD
530 iGPUs of the control-plane nodes. Affinity keys on `node.kubernetes.io/gpu-tier`, not
`extensions.talos.dev/i915`. `gpu.md` has the CEL selector rules and the `ResourceClaimTemplate`
immutability trap.
