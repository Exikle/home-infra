---
paths:
    - "kube/clusters/frostlink/apps/**"
    - "kube/clusters/frostlink/components/**"
---

# Frostlink — differences from Artemis

Frostlink is a single-node Talos cluster under `kube/clusters/frostlink/`.
`cluster-conventions.md` and `yaml-conventions.md` also load here and hold the shared rules. The
rules in this file win over any rule that those files label (Artemis). Tasks are
`mise run //kube/clusters/frostlink:<task>`.

## Apps

- Every app is `ks.yaml` plus `app/`. The `app/` folder holds `kustomization.yaml`
  and `helmrelease.yaml`, with the chart inline. Routes and ExternalSecrets are inline in the
  HelmRelease values.
- A directory with no HelmRelease also keeps a standalone `externalsecret.yaml`. To list every
  standalone one, run `find kube/clusters/frostlink -name externalsecret.yaml`. Set `target.name`
  explicitly. With one entry, the object gets the name of the release. Use `forceRename` only to
  keep an old name.

## Single node

- Workloads schedule on the control plane (`taints: $patch: delete` in
  `kube/clusters/frostlink/talos/patches/controlplane.yaml`). No `nodeSelector` is needed.
- Node work: `.agents/references/oci-talos.md`. Rebuild: `.agents/references/oci-rebuild.md`.

## Storage

- The default class is `openebs-zfs` (backed by ZFS). `miroir` does not exist here. Read
  `.agents/references/openebs-zfs.md`. It also covers backups (Kopiur to Cloudflare R2).

## Database and cache

Frostlink has one shared CNPG `Cluster/postgres-19` and one shared `Dragonfly`. Both are in the
`database` namespace. No app runs its own Postgres, Redis or Valkey.
`.agents/references/database.md` has the Frostlink detail and wins over this section.

- Onboarding is the same as Artemis: add `kube/components/postgres` to the app's `ks.yaml`
  (`.agents/references/postgres-dragonfly.md` § Onboarding an app onto shared Postgres). On
  Frostlink also set `POSTGRES_CA: root-ca`, the trust-manager bundle in every namespace.
- Apps connect straight to `postgres-19-rw.database.svc:5432` with a password over TLS. There is
  no pooler and no client certificate. Read the DSN from the `<app>-postgres` Secret, not the
  ConfigMap. The 1Password item `postgres-<owner>` lands in the `frostlink` vault.
- Do not add app roles to `spec.managed.roles` in the Cluster patch in
  `kube/clusters/frostlink/apps/database/postgres/cluster/kustomization.yaml`.
- If the app gets `role "<app>" does not exist (SQLSTATE 42704)`, the `DatabaseRole` did not
  reconcile. Read its state with `kubectl get databaseroles -n database --context frostlink`.

## Ingress

- There is one gateway: `external-gateway` in the `network` namespace. There is no
  `internal-gateway` and no `edge-gateway`. To publish a service, attach its route to
  `external-gateway`. external-dns then makes its DNS record (`oci-networking.md` § Gateway and
  § DNS).
- Network detail: `.agents/references/oci-networking.md`.

## Common mistakes

| Pattern              | Correct                          | Wrong                                |
| -------------------- | -------------------------------- | ------------------------------------ |
| Gateway              | `external-gateway` only          | `internal-gateway`, `edge-gateway`   |
| Storage class        | `openebs-zfs`                    | `miroir`, `local-path`, `ceph-block` |
| App needing Postgres | `kube/components/postgres`       | sidecar postgres, app-specific CNPG  |
| App cache            | shared Dragonfly (`database` ns) | sidecar Redis/Valkey                 |
