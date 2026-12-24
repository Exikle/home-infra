# Module: HelmRelease Template

The schema line below is the one that the `k8s-schema` hook writes for a HelmRelease with an
inline chart, on both clusters. The bjw-s app-template schema rejects `spec.chart`, so it does
not apply here.

Field order is in `.agents/instructions/yaml-conventions.md`, on both clusters. `postRenderers`
is last, and it is easy to forget. Only a couple of apps use it
(`.agents/references/observability.md`).

Frostlink: the route uses `external-gateway` in `namespace: network`, the only gateway there. The
gateway table below is for Artemis.

## Minimal template

```yaml
---
# yaml-language-server: $schema=https://k8s-schemas.home-operations.com/helm.toolkit.fluxcd.io/helmrelease_v2.json
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
    name: <app>
spec:
    chart:
        kind: OCIRepository
        spec:
            layerSelector:
                mediaType: application/vnd.cncf.helm.chart.content.v1.tar+gzip
                operation: copy
            ref:
                tag: <app-template version>
            url: oci://ghcr.io/bjw-s-labs/helm/app-template
    interval: 1h
    values:
        defaultPodOptions:
            securityContext:
                fsGroup: 1000
                fsGroupChangePolicy: OnRootMismatch
                runAsGroup: 1000
                runAsNonRoot: true
                runAsUser: 1000
        controllers:
            <app>:
                annotations:
                    reloader.stakater.com/auto: "true"
                containers:
                    app:
                        image:
                            repository: <image-repo>
                            tag: <tag>@sha256:<digest>
                        probes:
                            liveness:
                                enabled: true
                            readiness:
                                enabled: true
                        resources:
                            requests:
                                cpu: 10m
                                memory: 128Mi
                            limits:
                                memory: 512Mi
                        securityContext:
                            allowPrivilegeEscalation: false
                            capabilities:
                                drop:
                                    - ALL
                            readOnlyRootFilesystem: true
        persistence:
            tmp:
                type: emptyDir
                globalMounts:
                    - path: /tmp
        route:
            app:
                hostnames:
                    - <hostname>
                parentRefs:
                    - name: internal-gateway
                      namespace: network
        service:
            app:
                ports:
                    http:
                        port: <port>
```

## The chart

The chart is inline, so the app has no `ocirepository.yaml`. Flux creates the OCIRepository
itself and names it `<namespace>-<name>`. The rules for the chart (the `bjw-s-labs` URL, a bare
chart tag, no OCIRepository shared between apps) are in `cluster-conventions.md` § Helm /
app-template, which wins.

- `ref.tag` is the version of the app-template chart, not the tag of the app image.
- A chart that is not app-template sets its own `url` and `ref.tag` in the same place.

### Values that drift: recover them from the tree

Renovate bumps `ref.tag` across the whole fleet, so a number written here goes stale by design.
This command prints the current app-template tag. It reads only the HelmReleases that point at
app-template, because the fleet also has many other charts:

```bash
grep -rh -B1 'url: oci://.*app-template' --include=helmrelease.yaml kube | grep 'tag:' | sort | uniq -c | sort -rn | head -1
```

## With kopiur backup

Change the controller and add a claim template. The rest of the template stays. On Frostlink the
`storageClass` is `openebs-zfs`.

```yaml
controllers:
    <app>:
        type: statefulset
        statefulset:
            podManagementPolicy: Parallel
            volumeClaimTemplates:
                - name: config
                  size: <size>
                  storageClass: miroir
                  dataSourceRef:
                      apiGroup: kopiur.home-operations.com
                      kind: Restore
                      name: "{{ .Release.Name }}"
                  globalMounts:
                      - path: /config
```

`.agents/references/kopiur.md` § Backing up an app has the rules: the claim name, the workload
name, the mounts and the restore timeout.

## Gateways: pick by hostname suffix

These are the Artemis gateways:

| Gateway            | Hostnames                        | Exposure                                      |
| ------------------ | -------------------------------- | --------------------------------------------- |
| `internal-gateway` | `*.dcunha.io`                    | LAN only                                      |
| `edge-gateway`     | `*.frostlink.dev`, `*.dcunha.io` | Public via towonel (and LAN); `:80` redirects |
| `external-gateway` | —                                | Legacy, no routes. Do not use on Artemis      |

All three live in `namespace: network`. Every public app goes on `edge-gateway`, whichever
domain. A `*.dcunha.io` route there must not pin `sectionName: https`, because that is the
`frostlink.dev` listener. Use `https-dcunha` or omit it. To give an app a second hostname,
add a second named route:

```yaml
route:
    app:
        hostnames:
            - <app>.dcunha.io
        parentRefs:
            - name: edge-gateway
              namespace: network
    frostlink:
        hostnames:
            - <app>.frostlink.dev
        parentRefs:
            - name: edge-gateway
              namespace: network
```

Details, the listener table and the towonel origin mapping: `.agents/references/towonel-agent.md`
(wins over this table).

## Notes

The shared rules for app-template apps (no `TZ`, the reloader annotation, routes inline, no
comments in manifests, field order) are in `cluster-conventions.md` and `yaml-conventions.md`.
Those files win. These notes are only about this template:

- Do not add `namespace:` to metadata. The `targetNamespace` of the Flux Kustomization injects it.
- `fsGroup: 1000` is needed only when the app uses a PVC.
- `readOnlyRootFilesystem: true` requires a `tmp` emptyDir entry. If the pod has more than one
  container, use `advancedMounts` with a `subPath` per path. For a single container, `globalMounts`
  is fine.
- Remove the `persistence` block entirely if the app has no PVC and no writable paths.
- Remove the `route` block if no ingress is needed.
- Omit the `startup` probe unless the app is slow to start. app-template turns every probe off
  unless you set `enabled: true`.
