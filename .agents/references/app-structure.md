# App Directory Structure — home-infra

These are the canonical shapes for an app directory. `cluster-conventions.md` § App Directory
Structure carries the rules (one `ks.yaml` per app, no grouping directory, alphabetical
`resources` in the `kustomization.yaml` of each namespace), and it wins. This file carries the
five shapes and their tradeoffs. Read it when you create an app, split a multi-component app, or
decide whether something is a fleet.

### One folder per app

```text
kube/apps/<namespace>/<app>/
├── ks.yaml                  # the Flux Kustomizations of the app
├── base/                    # what both clusters share; only there if something is shared
├── artemis/                 # exists when Artemis runs the app: its differences
└── frostlink/               # exists when Frostlink runs the app: its differences
```

The cluster folders show which clusters run an app. A cluster that adds nothing still has its
folder, with only `resources: [../base]` in its `kustomization.yaml`. An app that one cluster runs
has one cluster folder, which holds all of its manifests, and no `base/`.

### Single-component app (the common case)

```text
kube/apps/kube-system/descheduler/
├── ks.yaml                  # one Flux Kustomization, name: <app>, path: .../<app>/artemis
└── artemis/
    ├── kustomization.yaml
    └── helmrelease.yaml     # chart inline in spec.chart; HTTPRoutes and ExternalSecrets in values, not separate files
```

### Multi-component app

The `ks.yaml` has N Kustomization documents, one per sub-directory of the cluster folder (and of
`base/`, if the app has one). The primary component is named `app/`. The other components are
named for what they are (`microservices/`, `machine-learning/`, `cluster/`, `instance/`,
`operator/`).

```text
kube/apps/media/immich/
├── ks.yaml                  # 3 Kustomizations: immich-app, immich-microservices,
│                            # immich-machine-learning
└── artemis/
    ├── app/
    ├── machine-learning/
    └── microservices/
```

The naming and label rules are in `cluster-conventions.md` § App Directory Structure, which wins.
Two examples from the tree:

- All the immich Kustomizations label `immich`, because the components are one product.
  `dependsOn` between them uses the `<app>-<component>` names.
- `observability/victoria` labels each component, because they are separate deployables. Its
  names (`vm-operator`, `vm-agent`, `vm-single`, `vm-alert`) are a known exception to
  `<app>-<component>`.

### Operator and operand

If the operator serves the whole cluster, it gets its own namespace: `cnpg-system`,
`dragonfly-system`, `kopiur-system`, `external-secrets`. Operands then live in the consuming
namespace and use `dependsOn` across namespaces.

If the operand of the operator lives in the same namespace, the operator is a sub-directory of
the app directory of the operand. It is never a sibling top-level app directory.

```text
kube/apps/security/zitadel/
├── ks.yaml                  # zitadel, zitadel-operator, zitadel-instance,
│                            # zitadel-groups, zitadel-external-clients
└── artemis/
    ├── app/
    ├── operator/
    ├── instance/
    ├── groups/
    └── external-clients/
```

Same shape:
`observability/victoria` (`operator`, `agent`, `scrapes`, `app`, `alert`, on both clusters),
`observability/grafana` (`app`, `instance`), `cortex/llmkube` (`app`, `models`).

### CR collections

A directory of many CRs of the same kind, reconciled by one Kustomization, is a sub-directory of
the app that owns the controller, inside the cluster folder: `upgrades/` in `tuppr`, `networks/` in
`multus`, `jobs/` in `renovate-operator`, `groups/` in `zitadel`, `models/` in `llmkube`.

### Fleets

Many similar workloads that are operationally one thing are one app directory with one
Kustomization. The members are kustomize sub-directories, wired by `resources:` in the parent
`kustomization.yaml`. Each member keeps its own `kustomization.yaml`, so a member can carry its
own `configMapGenerator` or extra resources.

```text
kube/apps/external-endpoints/services/
├── ks.yaml                  # ONE Kustomization, name: external-endpoints
└── artemis/
    ├── kustomization.yaml   # resources: one line per folder below
    ├── forgejo/
    ├── garage/
    ├── pve/
    ├── templates/
    ├── truenas/
    └── …
```

The tradeoff is deliberate. One Kustomization means one failure domain, so a build error in one
member stalls them all. Before you commit, make sure that the fleet renders with
`mise run //kube/clusters/artemis:render-ks <ns> <ks>`. Prefer a fleet over N near-identical
`ks.yaml` files when N is more than about three and the members share a lifecycle and a single
controller.

Do not template a fleet into a component or a ResourceSet unless the members are uniform. A
component or ResourceSet is right when the resource skeleton is identical and only a few scalars
vary. Examples are `kube/components/kopiur` (`${APP}`, `${KOPIUR_CLAIM}`),
`kube/components/postgres` (`${APP}`), and the `agentgateway-opencode-go` ResourceSet in
`models/` in `cortex/agentgateway`. Members can differ in structure: different auth mechanisms, some
with a workload and some without, per-member volumes or RBAC. In that case, templating hides the
differences and breaks schema validation and editor completion. It also takes the pinned `image:`
lines out of reach of Renovate. Keep those as readable per-member manifests. `cortex/mcp` is that
case. It has several MCP servers (`ls kube/apps/cortex/mcp/artemis`) in one
`mcp-servers` Kustomization. Each has its own HelmRelease, because their RBAC, generated
ConfigMaps and secrets all differ.

### Shared apps

An app that both clusters run is a shared app. What a cluster runs is in its lists, and the apps are
in `kube/apps/`:

```text
kube/apps/<ns>/
  namespace.yaml               the namespace, once for both clusters
  <app>/                       one folder per app
kube/clusters/<cluster>/
  flux/                        where Flux starts
    ks.yaml                    the Flux Kustomization `base`, path ./kube/clusters/<cluster>/apps
    cluster-vars.yaml          the variables of this cluster, such as CLUSTER_DOMAIN
  apps/kustomization.yaml      lists every <ns>/ folder below
  apps/<ns>/kustomization.yaml lists the namespace, the ks.yaml of every app that this cluster runs,
                               and the components of the namespace
```

`kube/clusters/<cluster>/apps/` holds lists and no manifests. It shows everything that the cluster
runs. An entry names the real file, for example `../../../../apps/kube-system/reloader/ks.yaml`. A
shared app is in the lists of both clusters.

The root Kustomization applies only `flux/`. The Flux Kustomization `base` in `flux/ks.yaml` then
applies every app.

The global variables are in the ConfigMap `cluster-vars` (`flux/cluster-vars.yaml`), one file per
cluster. `base` reads it with `postBuild.substituteFrom`, and the component
`kube/components/cluster-vars` hands every variable to every app. So a file of an app can use
`${CLUSTER}`, `${CLUSTER_DOMAIN}` and `${CLUSTER_POD_CIDR}`, unless the file or its Kustomization
opts out as below. A per-cluster patch must merge into `postBuild.substitute`, because replacing
`/spec/postBuild` drops them. To add a variable, put it in both `cluster-vars.yaml` files and in the
component. `check-kube-menus.py` fails when they differ. Land it before the first file that uses it,
or an app can briefly apply an empty value.

Flux therefore fills in variables in every app, and an unknown `${NAME}` becomes empty.
An expression that Flux cannot parse, such as `${{ x }}` or `${a.b}`, fails the build. A file that
needs a literal `${NAME}` carries `kustomize.toolkit.fluxcd.io/substitute: disabled`. If
you cannot annotate it, because it comes from another repo, put the label
`home-infra/cluster-vars: disabled` on its Kustomization, as `cnpg-catalog-signed` does.

Don't use the variables in the values of any app that bootstrap installs
(`kube/clusters/<cluster>/bootstrap/`), such as `flux-operator` or `cloudflare-dns`: bootstrap reads
those files without Flux.

The component `kube/components/flux-defaults`, in the `apps/kustomization.yaml` of each cluster, sets
the Flux defaults on every app: `deletionPolicy`, `retryInterval`, and the HelmRelease defaults
(`flux-patterns.md` § Defaults).

Every namespace lives once, in `kube/apps/<ns>/namespace.yaml`, and the list of
each cluster names it. Both clusters get every namespace, so a cluster can hold a namespace that it runs nothing in. Where the
two clusters used to label a namespace differently, the file carries the labels of both
(2026-11-22), so no namespace lost a label. Every namespace carries
`kustomize.toolkit.fluxcd.io/prune: disabled`.

Every `spec.path` is a folder inside the app's own cluster folder:

- `./kube/apps/<ns>/<app>/${CLUSTER}` for an app that both clusters run, or `.../${CLUSTER}/<part>`
  for one part of it.
- `./kube/apps/<ns>/<app>/artemis` (or `frostlink`) for an app that one cluster runs.

`scripts/check-kube-menus.py` (an `hk` step) enforces the shape. It follows the same lists as Flux:

- Every `ks.yaml` and `namespace.yaml` is in a list, once, in the list of its own namespace. Every
  entry exists. No entry is commented out.
- A cluster folder exists exactly when that cluster lists the app. An app folder holds only
  `ks.yaml`, `base/` and cluster folders.
- Every Kustomization name is used once per namespace and cluster. Its path is inside the app's own
  cluster folder, and it reads the artifact of its own app.
- No app reads another app or the folder of another cluster, `base/` reads no cluster folder, and no
  component reads an app. `land` relies on this. A Flux patch adds only paths in `kube/components/`.
- Every Kustomize file is named `kustomization.yaml`.
- Both `cluster-vars.yaml` files set exactly the variables that `kube/components/cluster-vars` hands
  on.
- `kube/clusters/<cluster>/apps/` holds only lists.

`scripts/check-root-lists.sh` checks that `flux/kustomization.yaml` lists its two files, and that
`apps/kustomization.yaml` has both components and lists every namespace folder. Flux skips one that is not listed.

A change to an app's `base/` or `ks.yaml`, or to `kube/components/`, reaches both clusters in one
push, so test it on both before you commit. A change in a cluster folder reaches that cluster only.

#### Per-cluster differences

The differences of a cluster go in its cluster folder. Its `kustomization.yaml` lists the base folder
as a resource and adds what differs. `cert-manager` is the example:

```text
kube/apps/cert-manager/cert-manager/
  ks.yaml                  path: ./kube/apps/cert-manager/cert-manager/${CLUSTER}
  base/
    helmrelease.yaml       valuesFrom: ConfigMap cert-manager-values, valuesKey values.yaml, optional: true
  artemis/
    kustomization.yaml     resources: ../base, plus the files below. configMapGenerator
                           cert-manager-values from values.yaml, label reconcile.fluxcd.io/watch: Enabled
    values.yaml            only the values that differ on Artemis
    grafanadashboard.yaml  object that only Artemis runs
  frostlink/
    kustomization.yaml     resources: ../base
```

An app with several parts repeats the part in both places: `artemis/app/` lists `../../base/app`.
The artifact keeps every folder at its repo path, so these paths work both in the repo and in the
artifact.

The ConfigMap and the HelmRelease come from one Kustomization, so they need no `dependsOn` between
them.

A Kustomization field that differs per cluster, for example an extra `dependsOn`, cannot go in the
shared `ks.yaml`. It goes in `ks-patch.yaml` in the cluster folder of the app. The namespace list of
that cluster names it under `patches:`. To list them, run `fd ks-patch kube/apps`.
Artemis adds `dependsOn: cert-manager` to `k8tz`. Frostlink adds `fediverse/apoci` and
`network/envoy-gateway` to `flux-instance`. An extra part of a shared app that
only one cluster runs gets its own Kustomization in a `ks.yaml` in that cluster's folder of the app,
and that cluster's list names it. For example, `kube/apps/flux-system/flux-operator/artemis/` has
`ks.yaml` and `oidc/`.

Flux merges `valuesFrom` first and the inline `values` last, so the inline values win. The base
HelmRelease must therefore hold only the values that every cluster shares. A key that differs
goes in the `values.yaml` of each cluster, never in the base. If the base sets it, the cluster
value is silently lost.

Put the ConfigMap in the cluster folder of the app, not in a namespace list. flate does not
render the root Kustomization, so it cannot see objects that only the list creates. The
ConfigMap carries `reconcile.fluxcd.io/watch: Enabled`, so a change to it starts a Helm upgrade.

`render-ks` renders the Flux objects of one Kustomization, not the output of the chart. So it does
not show the values that a HelmRelease gets. To see the chart output with the values of a
cluster, run `flate build all -n <namespace> --path kube/clusters/<cluster>`. Then select the
objects that carry the label `helm.toolkit.fluxcd.io/name: <name>`. That render applies the
`valuesFrom` ConfigMap of the cluster.

### Add an app

The `deploy-app` skill has every step. In short:

1. Make `kube/apps/<ns>/<app>/` with a `ks.yaml` and one folder for each cluster that runs the app.
   Put what the clusters share in `base/`.
2. Add the `ks.yaml` to `kube/clusters/<cluster>/apps/<ns>/kustomization.yaml` of each of those
   clusters.
3. Render it: `mise run //kube/clusters/<cluster>:render-ks <ns> <ks>`.
4. Test it live, then land it (`commit-style.md` § The sequence).

### Remove an app

Removing an app stops it and deletes its objects. Get the user's go-ahead first.

1. Look for users of the app: `rg '<app>' kube .renovate`. Remove each `dependsOn`, route or check
   that names it. An app with a missing `dependsOn` never becomes Ready.
2. Read the two lists below, and decide with the user what happens to the data. If it matters, take a
   last backup and check that it finished: `mise run //kube/clusters/<cluster>:snapshot-pvc <ns> <policy>`.
   An app with no `SnapshotPolicy` has no backup, so copy its data out first.
3. Remove the `ks.yaml` entry from `kube/clusters/<cluster>/apps/<ns>/kustomization.yaml`, and the
   `patches:` entry of the app if it has one. In the same commit, delete the folders:
    - No cluster runs it any more: delete `kube/apps/<ns>/<app>/`.
    - One cluster still runs it: delete only the folder of the other cluster, and put the name of the
      cluster that stays in `spec.path`, in place of `${CLUSTER}`. Fold `base/` into its folder.
4. If the app has `replicas: 0`, leave that in the commit before the removal. If you take it out in the
   same commit, the app can start again before Flux deletes it.
5. Run `mise exec -- hk check --all`. `kube-menus` names each list entry, folder and `dependsOn` that
   you missed. It does not see routes, alerts or docs. `land-tests` uses some real apps as examples. If
   it names the app that you removed, use another app in that test.
6. Make sure that the Kustomization of the app and its HelmReleases are not suspended. Flux deletes a
   suspended one without its objects, and those keep running with nothing in charge of them.
7. Land it. `test-ks` cannot test a removal, and `land` cannot find an app that is gone. So suspend
   `base` with `mise run //kube/clusters/<cluster>:suspend-ks flux-system base`, and give `land` the
   target `<cluster>:flux-system/base` and `--remove <name>` for each object that goes away. Without that
   flag `land` stops and prints the names, each with its owner after the `@`. A
   HelmRelease also shows its chart, and any release name or namespace it sets, after a `#`. They cover everything in the cluster lists, and the
   HelmReleases, CRDs, Gateways, volume claims, backups, databases, logins, ExternalSecrets and secret stores of each app. Read
   them: each one is deleted, unless the second list below keeps it. Other objects, such as routes, network
   policies and plain Secrets, are deleted without a line. `land` resumes `base`, which then deletes the Kustomization of
   the app and its objects. Do this for each cluster that loses the app.
8. Check that nothing of the app runs: `kubectl get ks,hr,pods -n <ns> --context <cluster>`.

These are deleted with the app, and a new install does not bring them back:

- A PVC that the chart makes itself, unless it has the annotation `helm.sh/resource-policy: keep`. Every
  StorageClass deletes the data with the PVC. Examples are `crowdsec-db-pvc` and `crowdsec-config-pvc`
  on Frostlink, which have no backup. To list them:
  `kubectl get pvc -n <ns> -l app.kubernetes.io/managed-by=Helm --context <cluster>`.
- Passwords and keys that the cluster made (`refreshPolicy: CreatedOnce`), such as `paperless-generated`.
  If you keep the data, save these in 1Password first.
- The CRDs of an operator, unless the chart keeps them, and with them every object of those kinds in the
  cluster. For example, removing `external-secrets` deletes every ExternalSecret and its Secret. Do not
  remove an operator with this guide alone.

These stay on purpose. Delete them by hand, and only with the user's approval:

- The namespace, and every object with the annotation `kustomize.toolkit.fluxcd.io/prune: disabled`.
- The PVCs of a StatefulSet (`storage.md` § Orphaned PVCs) and the PVC of `kube/components/kopiur/pvc`.
- The kopiur backups in the bucket.
- The Postgres role and database, because both use the reclaim policy `retain`.
- The 1Password item, and a DNS record or SSO client that someone made by hand.

### Rename or move an app

A new Kustomization name, or a new namespace, looks to Flux like one removed app and one new app. If Flux
removes the old Kustomization before the new one owns the objects, it deletes them, and the lists in
§ Remove an app apply. `land` stops on it until you name each old
object with `--remove`, but a merge by hand gives no warning. Get the user's go-ahead first.

To rename only the folder, keep the Kustomization names. No object changes its owner, so one commit is enough:

1. Rename the folder. In its `ks.yaml`, change each `spec.path` and `spec.sourceRef.name`, because the
   artifact has the name of the folder. In the list of each cluster that runs the app, change each path of
   the app under `resources:` and `patches:`. Then run `rg --hidden -g '!.git' '<old folder>'` from the repo
   root, and change each path that it still finds.
2. Land it with `base`, as in § Remove an app, steps 5 to 7. If `land` asks for a `--remove`, something
   else changed too, so stop.
3. Check that the new artifact exists and that the Kustomization is Ready on it:
   `kubectl get externalartifacts,ks -n <ns> --context <cluster>`.

To rename the Kustomization, use three commits, each live before the next:

1. Take a last backup, as in § Remove an app, step 2. Then add
   `kustomize.toolkit.fluxcd.io/prune: disabled` under `spec.commonMetadata.annotations` of the old
   Kustomization and land it. Check that each object in `status.inventory` of the Kustomization has the
   annotation in the cluster.
2. Rename. Keep the annotation, the namespace, the name of each HelmRelease and the old value of `APP`. In
   the `ks.yaml`, write out every `*app` that names something that keeps its name: `APP`, which names the
   backups, the database and the login, and each HelmRelease or other object in `healthChecks`. Otherwise
   the new Kustomization waits for a HelmRelease that does not exist. Only its own name and labels change.
   Change each `dependsOn` that used the old name. Land it as in § Remove an app, steps 5 to 7.
3. Check that the new Kustomization is Ready, that the old one is gone, and that the UIDs of the HelmReleases
   and PVCs did not change. Then remove the annotation, but keep it if the app has `prune: false`.

To move one object to another Kustomization under the same name, use the same three commits, but put the
annotation on that object. `land` stops on the second commit, because the owner after the `@` changes. The old
Kustomization stays, so in the third commit check that the UID of the object did not change. Do not move an object from one HelmRelease to another this way: Helm ignores the annotation.

A new chart name, `releaseName`, `targetNamespace` or `storageNamespace` makes Helm uninstall the release and
install it again. That deletes the volume claims that the chart makes, unless they have
`helm.sh/resource-policy: keep`. `land` stops on this too. It does not stop on
`upgrade.remediation.strategy: uninstall`, which uninstalls a release after a failed upgrade, so do not use it.

A new namespace, HelmRelease name or `APP` cannot keep the objects. Treat it as a new app: add it beside the
old one, stop the old one, back up, restore into the new volume (`kopiur.md`), and check the data.
A restore that finds no snapshot starts with an empty volume and gives no error. Remove the old app
only after the user agrees that the data is right.

Never rename an operator, CoreDNS or Flux itself with this guide alone.

### Per-app artifacts

CI publishes one artifact per cluster (`ci.md` § `oci-push`), and the `flux-system` OCIRepository
pulls it. In each cluster, one Flux `ArtifactGenerator`, `apps`, cuts that artifact into one
artifact per app. source-watcher runs it. It lives in `kube/apps/flux-system/artifactgenerator.yaml`,
and both clusters apply that same file.

It uses `pathPattern: "@repo/kube/apps/{namespace}/{app}/${CLUSTER}"`. The `base` Kustomization fills
in `${CLUSTER}`, so each generator matches only the apps that its own cluster runs. For each one, it
makes one `ExternalArtifact` named `{app}` in the namespace `{namespace}`. So two apps with the same
folder name in two namespaces (for example `agentgateway`) do not clash. Each artifact holds these
folders, at their repo paths:

- `kube/apps/{namespace}/{app}/<cluster>/`.
- `kube/apps/{namespace}/{app}/base/`, if it exists.
- `kube/components/`.

The artifact leaves out the `ks.yaml` at the top of an app, because the lists read that from the whole
artifact. So a change to only that file makes no new app artifact. A `ks.yaml` in a cluster folder is
copied with the folder, so a change to it does.

The generator finds apps only by their cluster folders, never by their files. One generator for one
folder tree means that no two generators make an artifact with the same name. Before 2026-11-23,
a second `base` generator did, and the two deleted each other's artifacts.

To move the app folders, use three pushes, and check both clusters after each one: add the new folders,
switch `pathPattern` and every path, then delete the old folders. A pattern that matches no folder
deletes every app artifact.

`originRevision: "@repo"` gives each artifact the git revision of the source.

Every app Kustomization reads its own artifact:

```yaml
sourceRef:
    kind: ExternalArtifact
    name: <app folder name>
```

The artifact lives in the namespace of the Kustomization, so `sourceRef` has no `namespace`. The
name is the app folder, not the Kustomization name. All the Kustomizations in one `ks.yaml` read
the same artifact (for example `trust-manager` and `trust-manager-config`). The root `flux-system`
Kustomization and the `base` Kustomization read the `flux-system` OCIRepository. So do the
Kustomizations that a component or a ResourceSet generates.

A push therefore reconciles only the apps whose files changed. A change to a shared component
changes every artifact, so it reconciles every app. `dependsOn` waits for the matching revision
only when both Kustomizations read the same artifact, that is the same app folder. Across apps,
`dependsOn` gives order only. `land` waits until the `ExternalArtifact` of each target carries
the pushed revision before it resumes.

If an artifact goes missing (for example after a folder moves), run
`mise run //kube/clusters/<cluster>:sync-flux artifactgenerator apps`. Otherwise the generator
repairs it within an hour.

flate runs the generator offline from version 0.8.1. Earlier versions did not read
`artifacts[].namespace` or `copy[].optional`.

The layout has one home per app, not one artifact per namespace or per path prefix. Every path is a
real folder in git, as in the upstream `flux2-kustomize-helm-example`. A file in `base/` names no
cluster except through the cluster variables, and the artifact names stay plain. Every component is
in `kube/components/`, also one that a single cluster uses. This layout supersedes #3459 (flatten
`extras/`).

### Non-standard resource types

The rule (one resource per file, the filename is the lowercased kind, flat in the leaf directory)
is in `cluster-conventions.md` § App Directory Structure, which wins. Examples:
`grafanadashboard.yaml`, `servicemonitor.yaml`, `networkpolicy.yaml`, `securitypolicy.yaml`,
`resourceset.yaml`. A ClusterRole, its Binding and its ServiceAccount go
together in a single `rbac.yaml`.

A deployment that is not app-template has no `values.route` to write into. It gets a standalone
`httproute.yaml`. `find kube -name httproute.yaml` lists those files.

Non-YAML configuration payloads go in a `resources/` (or `config/`) sub-directory of the leaf
directory. A `configMapGenerator` mounts them, with `disableNameSuffixHash: true` and the
`kustomize.toolkit.fluxcd.io/substitute: disabled` annotation. Leave the annotation out only when
the payload uses the cluster variables, as `apoci-config` does.
