# Module: Directory Structure Template

Every app is one folder. `<cluster>` is `artemis` or `frostlink`. An app that one cluster runs:

```
kube/apps/<namespace>/<app>/
├── ks.yaml                   ← path: ./kube/apps/<namespace>/<app>/<cluster>
└── <cluster>/
    ├── kustomization.yaml
    └── helmrelease.yaml      ← secrets go inline under values.externalSecrets
```

An app that both clusters run:

```
kube/apps/<namespace>/<app>/
├── ks.yaml                   ← path: ./kube/apps/<namespace>/<app>/${CLUSTER}
├── base/
│   ├── kustomization.yaml
│   └── helmrelease.yaml
├── artemis/
│   └── kustomization.yaml    ← resources: ../base, plus what differs
└── frostlink/
    └── kustomization.yaml    ← resources: ../base, plus what differs
```

Both cluster folders must exist, even if they add nothing. `.agents/references/app-structure.md`
§ Per-cluster differences shows how a cluster adds its own values, and it wins. Frostlink also has
its own rules in `.agents/instructions/frostlink.md` § Apps.

## Verify structure

```bash
find kube/apps/<namespace>/<app> -type f | sort
mise exec -- hk check --step kube-menus --all
```
