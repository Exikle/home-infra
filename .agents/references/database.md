# Database — shared Postgres and surviving a primary change

Frostlink runs one CNPG `Cluster/postgres-19` with `instances: 2` and
`primaryUpdateMethod: switchover` in the `database` namespace. There is no pooler: apps connect
straight to `postgres-19-rw` with their own CNPG-generated password over TLS, through the shared
`kube/components/postgres` (issue #3968 Phase 3). The onboarding steps are in `.agents/instructions/frostlink.md` § Database
and cache. This file holds the reasons behind them. It also covers the other half: what every
client sees when the primary changes, and why the settings that let clients survive it look the
way they do.

Both instances run on the one node, so a node reboot still takes the whole database down. The
primary can move between the two pods. So never hardcode a pod name. Select the primary like this:

```bash
kubectl --context frostlink -n database get pod -l cnpg.io/cluster=postgres-19,cnpg.io/instanceRole=primary
```

## Why clients must tolerate a primary change

The usual trigger is a Renovate bump of the `postgresql` `ClusterImageCatalog`. Flux reconciles, the instances
roll, and the primary switches over or is recreated, at any time of day. The design target is
clients that survive the short break, not a database that never breaks.

The mautrix bridges used to stop within seconds of every Postgres recreation. Exit 15 is SIGTERM,
not 137. So it was never an OOM kill or memory pressure. The pods were long-lived, so these were
in-place container restarts, not rollouts.

### History: pgbouncer login-failure caching

The bridges used to crash-loop after the database came back, not during the outage. The old
pgbouncer Pooler cached a failed server login for `server_login_retry` seconds (default 15), and
mautrix treats a database error at startup as fatal. `server_login_retry: "0"` fixed it. The
Pooler is gone, so the bridges now hit Postgres directly and simply retry. Do not add a pooler
back without re-measuring this.

## Settings that exist only for this, and must not be "tidied" back

| Where                                               | Setting                                    | Why                                                                                                                                                                                    |
| --------------------------------------------------- | ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `apps/matrix/mautrix-{signal,whatsapp}` helmrelease | `timeoutSeconds: 5`, `failureThreshold: 6` | The liveness probe is a bare TCP connect with `periodSeconds: 30`. Unset, it uses a 1s timeout and 3 failures. That is 90s of tolerance, less than a Postgres restart. Now it is 180s. |
| `.renovate/frostlink.json5`                         | CNPG group, `schedule: ["* 4-6 * * 6"]`    | Puts the bumps that roll the primary into one weekly window. So the break is predictable and rare. It does not prevent the break.                                                      |

A liveness probe is for a deadlock, not for a dependency outage. A database that is gone for a
short time is a readiness matter. The probes stay, with looser values, because the bridges do not
prove that they recover from every stuck state on their own. The looser values are the careful
half of that argument. They do not mean that the probe is right.

## Verifying a change here

Delete the primary and watch the clients. This is the only test that runs the real path:

```bash
kubectl --context frostlink -n database delete pod -l cnpg.io/cluster=postgres-19,cnpg.io/instanceRole=primary
kubectl --context frostlink -n matrix get pods -w
```

The test passes when `restartCount` on both bridges does not change after Postgres is Ready again.

## apoci shares its role password with Artemis

apoci runs on both clusters from `kube/base/fediverse/apoci`, so both clusters would push the same
1Password item `postgres-apoci`. The store writes to the first vault that has the item, so
Frostlink's PushSecret overwrote the Artemis password. For now Frostlink reuses the Artemis
password: the `apoci` patch in `kube/clusters/frostlink/apps/flux-system/base/ks.yaml` drops the
PushSecret and sets the role to `password.mode: secret`, reading
`database/postgres-apoci-shared` (`cluster/externalsecret-apoci.yaml`). A rotation on Artemis
reaches Frostlink within 5 minutes, but apoci has no reloader, so restart it on both clusters.
Any other app that runs on both clusters hits the same name clash.

## CNPG PKI gotchas

- The replication certificate chains from the client CA, not the server CA. CNPG verifies
  `certificates.replicationTLSSecret` against `clientCASecret`, because replication is one more
  `clientcert=verify-full` client connection. Only `serverTLSSecret` verifies against
  `serverCASecret`. For this reason, `cluster/certificate.yaml` issues `postgres-replication-cert`
  from the `postgres-client-ca` ClusterIssuer, while `serverCASecret` is `root-ca`. If you get it
  backwards, the configuration looks correct but never connects.
- CNPG does not watch a cert-manager secret that it only references. It runs `setupPostgresPKI`
  again on a change to the Cluster spec, or on its own resync interval. It does not run it when the
  content of an external secret changes. After any CA or issuer change, the Cluster keeps reporting
  the stale `certificate signed by unknown authority` with no end. Force it:

    ```bash
    kubectl annotate cluster postgres-19 -n database --context frostlink cnpg.io/reconciliationLoop="$(date +%s)" --overwrite
    ```

    The words "only references" matter in that sentence. Every Certificate in
    `cluster/certificate.yaml` sets `secretTemplate.labels: {cnpg.io/reload: ""}`. That label makes
    CNPG watch the secret and push its contents to the instances. So a routine certificate renewal
    needs no action. The label does not make CNPG derive trust again when the CA or the issuer
    changes. The annotation above is for that case. If you add a Certificate here, copy the
    `cnpg.io/reload` label with it. Without the label, CNPG does not see even a plain renewal until
    the next resync.

- The server CA carries `nameConstraints`. Apps dial `postgres-19-rw.database.svc`, covered by
  `.database.svc`; the short `-r`, `-ro` and `-rw` names are listed for in-cluster tools. A new
  Cluster name needs its short names added in
  `kube/clusters/frostlink/apps/cert-manager/postgres-ca/app/kustomization.yaml`.
- `spec.monitoring.enablePodMonitor` is deprecated in the CNPG API itself
  (`kubectl explain cluster.spec.monitoring.enablePodMonitor --context frostlink`). The
  `PodMonitor` is written by hand in `kube/base/database/postgres/cluster/podmonitor.yaml`. Do not
  bring the field back.

## The shared Dragonfly has no consumers

`Dragonfly/dragonfly` in `database` is the cache and queue half of the shared data layer
(`frostlink.md` § Database and cache). To find its consumers, run
`grep -rn 'dragonfly.database' kube/clusters/frostlink`. Today the command finds none. The rules
for DB indexes, including the reserved index 0, are in `postgres-dragonfly.md` § Onboarding an app
onto shared Dragonfly, which wins.
