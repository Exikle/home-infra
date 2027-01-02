---
paths:
    - "kube/apps/**/*.yaml"
    - "kube/base/**/*.yaml"
    - "kube/components/**/*.yaml"
    - "kube/clusters/*/apps/**/*.yaml"
    - "kube/clusters/*/flux/**/*.yaml"
---

# YAML Conventions — home-infra

These rules cover everything in `kube/` that Flux reads. Frostlink has no YAML rule of
its own. This file is the authority for manifest shape.
`.agents/skills/modules/checklists/yaml-sorting.md` is the review checklist. It does not define
rules.

## What the tooling does for you

`hk.pkl` runs these steps at commit on the folders above:

- `yaml-order` (`scripts/normalize-yaml-order.py`) sets the key order of the document top level
  (`apiVersion → kind → metadata → spec`), `metadata` (`name → namespace → annotations →
  labels`), the Flux Kustomization `spec`, the HelmRelease `spec`, app-template `spec.values`
  (found by its `defaultPodOptions` key) and its `controllers`, `containers`, `initContainers`, `persistence`, `service` and `route`
  entries, the `spec` of OCIRepository, ExternalSecret, GitRepository and HelmRepository, the
  `spec.chart.spec` of a HelmRelease with an inline chart (sorted alphabetically), and
  `kustomization.yaml` with its `resources` list. The lists at the top of the script are the
  canonical orders. Run it instead of sorting by hand. It reorders, and it never adds or deletes
  a field.
- `k8s-schema` (`hooks/k8s_yaml_schema.py`) writes the `# yaml-language-server: $schema=` line.
  Leave it in place.
- `yaml-comments` (`scripts/check-yaml-comments.py`) fails the commit on a comment.
- oxfmt formats every `*.yaml` file. Inside markdown fences it uses 4-space indentation, but
  manifests use 2. Copy structure from a doc template, not indentation.

## ks.yaml

The Flux Kustomization `spec` keeps a semantic order, not the alphabetical order of the upstream
home-operations repos. Do not "fix" it to match upstream. `KS_SPEC_ORDER` in the script wins:
`targetNamespace → commonMetadata → path → prune → sourceRef → interval → retryInterval → timeout
→ dependsOn → components → postBuild → wait → healthCheckExprs → healthChecks`.

Every Flux Kustomization document declares `wait`, on both clusters. No hook checks this.

## What you must still do by hand

- Start every document with `---`, the first one too. The normalizer adds it only to a file that
  it rewrites.
- Outside the orders above, sort keys alphabetically at every level. Put `enabled` first in any
  section that has it.
- Do not reorder the named entries of a map (`persistence.config`, `persistence.media`, …). Only
  the keys inside each entry follow the rules.
- An anchor comes before every alias of it. If alphabetical order puts `&name` after its first
  `*name`, the anchor wins and moves to the top of its section, like `enabled`. Define it at
  first natural use (`port: &port 8000`).
- In a container's `resources`, put `requests` before `limits`.
- Do not sort inside string values, and do not reorder vendored content (upstream chart values,
  dashboard JSON, alert rules). A chart that is not app-template keeps its own values layout.
- Quote env values that YAML otherwise coerces: `"true"`, `"1"`, `"60"`.
- Put one kind in each file, named by the lowercased kind. Several objects of that kind share the
  file as separate documents. Two exceptions: `ks.yaml` holds all of the Flux Kustomizations of an
  app, and the inline `externalSecrets` of app-template live in `helmrelease.yaml`.
- For a new app, add its `ks.yaml` to the namespace list (`cluster-conventions.md` § App Directory
  Structure).

## No Restating Defaults

A manifest states what it changes. Delete a field whose value is already the default of the
chart, the Kubernetes API or the CRD. Before you delete it, prove the default from the chart's
`values.yaml`, the `+kubebuilder:default` of the CRD, or the API reference, not from memory.
Cite that source.

The repo's own Flux defaults count too. Do not set `retryInterval` in a `ks.yaml`, or any
`install`, `upgrade`, `rollback` or `driftDetection` field that the defaults patch sets in a
HelmRelease. The patch wins over the app (`flux-patterns.md` § Defaults wins).

Keep these, although they look like defaults:

| Field                                  | Why it stays                                                                                               |
| -------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `wait` on a Flux Kustomization         | It gates `dependsOn` order, so a reader needs the answer without knowing the Flux default.                 |
| `enabled: true`                        | It is the first field of any section that has one.                                                         |
| `prune` (Flux Kustomization)           | `+required` in the CRD. No default exists.                                                                 |
| `strategy: RollingUpdate` (Deployment) | The app-template default is `Recreate`. `Recreate` is the redundant one.                                   |
| `strategy: Recreate` (StatefulSet)     | The app-template default is `RollingUpdate`, which can leave a stuck pod blocking its own fix.             |
| `replicas: 1` (app-template)           | The chart default is `null`, which lets an HPA or a manual scale own the count. `1` makes Flux enforce it. |
| `layerSelector` (inline chart)         | Unverified. A Helm OCI artifact can carry more than one layer. Do not delete it without a test.            |

A script that iterates over top-level documents does not see a resource templated inside a Flux
`ResourceSet` (for example `components/oidc/clients/resourceset.yaml`). Read ResourceSet
bodies when you sweep for a field.

## No Comments in Manifests

Manifests carry configuration, not prose: no rationale, no incident history, no "keep this
ordered" warnings, no commented-out alternatives. Put the rationale in
`.agents/references/<topic>.md`. The rule also covers the repo-root `.renovaterc.json5` and the
files in `.renovate/`, which the hook does not check.

The hook skips `resources/` folders. It allows three machine-oriented comments: the
`yaml-language-server` schema line, anchor markers (`# &name`, `# *name …`) and Renovate
directives (`# renovate: datasource=…`). To check by hand, run
`python3 scripts/check-yaml-comments.py`.

A `script:` or `command:` block scalar is a program, and it can carry code comments. Keep each one
to one terse line that says what the next lines do. The reasoning goes in the reference doc. If a
constraint is dangerous to violate, reviewers cite that doc. For example, the CoreDNS
`template` plugin order is in `networking.md` § CoreDNS, and the kopiur R2 credential key
warning is in `openebs-zfs.md`.
