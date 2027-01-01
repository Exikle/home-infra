# Reference: Observability — home-infra

## Grafana Operator

- The namespace of a `GrafanaDashboard` is the name of its Grafana folder. Always deploy a
  GrafanaDashboard in the namespace of its app (for example `miroir-system` or `kopiur-system`).
- Grafana is a `Grafana` CR (`observability/grafana/instance/grafana.yaml`). The operator
  reconciles it into Deployment `grafana-deployment`. It is not an app-template HelmRelease. There
  is no `GrafanaFolder` CR.
- Grafana is stateless. Its database is the shared Postgres (`grafana` on `postgres-19-rw`,
  `sslmode=verify-full`), and `/var/lib/grafana` is an `emptyDir`. There is no PVC. Everything that
  Grafana serves comes from CRDs. The admin password comes from an ExternalSecret, and users come
  from Zitadel OIDC. A wiped pod loses nothing. Plugins download again on start.
- One thing is not in Git: the `grafana-mcp` service account and its token. The token value is in
  1Password, but the account itself is in the Postgres database. If anyone rebuilds that database,
  recreate the service account in the UI and update `GRAFANA_SERVICE_ACCOUNT_TOKEN`. If you do not,
  the Grafana MCP server breaks.
- A stray GrafanaDashboard in `default`, from an app that lives in another namespace, overrides
  the copy in the correct namespace. If a folder looks wrong in Grafana, run
  `kubectl get grafanadashboard -n default --context artemis` first. A dashboard of an app that
  lives in `default` (for example `komga`) belongs there.

### `datasourceName` is the CR's `spec.datasource.name`, not the CR's own name

A wrong name is the most common reason that a dashboard renders with empty panels. The repo
defines five datasources in `observability/grafana/instance/grafanadatasource.yaml`. One of them
has a CR name that differs from the datasource name:

| CR (`grafanadatasource` in `observability`) | `datasourceName` to use in a dashboard | Type                              |
| ------------------------------------------- | -------------------------------------- | --------------------------------- |
| `prometheus`                                | `prometheus`                           | `prometheus`                      |
| `prometheus-frostlink`                      | `prometheus-frostlink`                 | `prometheus`                      |
| `prometheus-hestia`                         | `prometheus-hestia`                    | `prometheus`                      |
| `alertmanager`                              | `alertmanager`                         | `alertmanager`                    |
| `victoria-logs`                             | `VictoriaLogs`                         | `victoriametrics-logs-datasource` |

All three Prometheus datasources point at `http://victoria-metrics-server.observability.svc.cluster.local:8428`.
Use `prometheus` for Artemis panels, because vendored dashboards expect that name. Use
`prometheus-frostlink` for Frostlink panels and `prometheus-hestia` for panels that show only hestia
(§ One cluster per reader).

Before you write a dashboard, make sure that the names are right:

```bash
kubectl get grafanadatasource -A --context artemis \
  -o 'custom-columns=CR:.metadata.name,NAME:.spec.datasource.name,TYPE:.spec.datasource.type'
```

## ServiceMonitor / PodMonitor Bootstrap Gap

A HelmRelease that renders a `ServiceMonitor` or `PodMonitor` fails when the
`monitoring.coreos.com` CRDs do not exist yet. The CRDs come from bootstrap, not from Flux
(§ Where the `monitoring.coreos.com` CRDs come from).

On both clusters, the `base` stage of bootstrap applies the CRDs from `helmfile.d/00-crds.yaml`
before the `apps` stage starts Flux. So the gap happens only when that CRD step was skipped or failed.

To recover, do these steps:

1. In `kube/clusters/<cluster>/bootstrap`, run the command below. It is the CRD step of the `base` task in
   `kube/clusters/bootstrap-tasks.toml`. Do not run all of `base`, because it also applies namespaces and
   bootstrap secrets. Never run `helmfile sync` or `helmfile apply` on that file, because that installs
   the full charts.

    ```sh
    mise exec -- bash -euo pipefail -c '
    helmfile -f helmfile.d/00-crds.yaml template -q |
      yq ea -e "select(.kind == \"CustomResourceDefinition\")" |
      kubectl --context "${KUBE_CONTEXT:?}" apply --server-side \
        --field-manager "${BOOTSTRAP_FIELD_MANAGER:?}" --force-conflicts -f -'
    ```

2. Force-sync each HelmRelease that failed to create its monitor:
   `mise run //kube/clusters/<cluster>:sync-flux hr <app>`.

## What the metrics stack actually is

Metrics are VictoriaMetrics, put together piece by piece. Both clusters run the same stack. It
is a shared app in `kube/base/observability/victoria/`, and each cluster keeps its differences in
`kube/clusters/<cluster>/apps/observability/victoria/` (no `ks.yaml`). The VM operator watches
`ServiceMonitor`, `PodMonitor` and `PrometheusRule`. It copies each one into its own
`VMServiceScrape`, `VMPodScrape` or `VMRule`. So both APIs are live, and a chart that ships
either one works with no change.

| Kustomization | Base folder                                                                                                                                                            | Cluster folder                                                                                     | Resulting workload                    |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- | ------------------------------------- |
| `vm-operator` | `operator/`: `victoria-metrics-operator` chart                                                                                                                         | none                                                                                               | Deployment `vm-operator`              |
| `vm-agent`    | `agent/`: the `VMAgent` CR (`cluster: ${CLUSTER}`), the kubelet `VMNodeScrape`s, and the apiserver, etcd, scheduler, controller-manager and CoreDNS `VMServiceScrape`s | `agent/`: Artemis adds the netdata, forgejo, gatus-frostlink, pantheon and atlas `VMStaticScrape`s | Deployment `vmagent-vmagent`          |
| `vm-scrapes`  | `scrapes/`: headless Services in `kube-system` that the control-plane scrapes select                                                                                   | none                                                                                               | none                                  |
| `vm-single`   | `app/`: `victoria-metrics-single` chart, shared values only                                                                                                            | `app/values.yaml` (ConfigMap `vm-single-values`): retention, storage, resources, the Artemis route | StatefulSet `victoria-metrics-server` |
| `vm-alert`    | `alert/`: the `VMAlert` CR plus the shared `cluster-baseline` `VMRule`                                                                                                 | `alert/vmrule.yaml`: the `artemis` or `frostlink` `VMRule`                                         | Deployment `vmalert-vmalert`          |

Logs are not in `kube/base`. Artemis runs `victoria-logs`, `fluent-bit` and `talos-logs` as
cluster-only apps in `kube/clusters/artemis/apps/observability/`. Frostlink runs only its own
`fluent-bit`, which sends its pod logs to the Artemis store (§ Private write path from Frostlink).

The pod logs of both clusters, the Talos logs of Artemis and the journal of hestia carry a `cluster`
field. Search `{cluster="frostlink"}`, `{cluster="artemis"}` or `{cluster="hestia"}`. The field replaces
any `cluster` field that the app wrote. Older logs and syslog have no `cluster` field.

`victoria-logs/app/persistentvolumeclaim.yaml` sets the size of the log volume. The chart still says
`size: 8Gi`, because the claim template of a StatefulSet cannot change. To grow the volume, change
only the claim file. It can never shrink.

VictoriaLogs keeps logs for up to 14 days. When its log data is larger than 80% of the volume, it
deletes the oldest days first, but never the two newest days that it has stored. It checks about every
10 seconds, so a burst of logs can still fill the volume. If new logs stop, look at
`vl_storage_is_read_only` and `vl_free_disk_space_bytes`. Do not wait for
`KubePersistentVolumeFillingUp`, which needs an hour. Then find the noisy app or make the volume larger.

`fluent-bit` and `talos-logs` keep unsent logs on the disk of each node while VictoriaLogs is down, up
to 1 GB and 256 MB. After that, they drop the oldest logs, and `PodLogsDropped` or
`TalosLogsNotShipping` fires.

If a `fluent-bit` pod does not start and its log says `file is not a database`, its position file is
damaged. Delete the file on that node, then delete the pod. The queue stays. The pod then reads all
current log files on that node from the start, so some lines appear twice:

```bash
kubectl debug node/<node> -n observability --context artemis --image=busybox:stable -- \
  sh -c 'rm -f /host/var/lib/fluent-bit/tail.db*'
```

### Control-plane scrapes

kube-controller-manager, kube-scheduler and etcd are static host-network pods. The scrapes
reach them through headless Services in `kube-system` (`vm-controller-manager`, `vm-scheduler`,
`vm-etcd`, `vm-coredns`, `vm-apiserver`), not through hard-coded IPs. `vm-etcd` selects
`component: kube-apiserver` because the etcd pod carries no label. It sits on every
control-plane node, and the Talos config makes etcd listen on `0.0.0.0:2381`.

The scrapes select the Services by `app.kubernetes.io/component`, not by
`app.kubernetes.io/name`. The `commonMetadata` of the Kustomization overwrites the `name` label
with `vm-scrapes`, so a selector on the name matches nothing. Frostlink had exactly that bug until
2026-12, and it scraped none of the four.

Each scrape keeps the old job names (`kube-etcd`, `kube-scheduler`, `kube-controller-manager`),
because `EtcdHighFsyncDurations` uses `job="kube-etcd"`. Each one, kube-apiserver too, sets
`instance` to the node name from `__meta_kubernetes_endpoint_node_name`, which is `talos-cp-0x`
on Artemis. The apiserver goes through `vm-apiserver` (selecting the static pods), not the
`default/kubernetes` Service, because the endpoints of that Service carry no node name.

### Memory and the dropped apiserver histograms

VictoriaMetrics memory follows the number of active series, and one broad query adds a lot on top.
On 2026-12-31 the Artemis store was OOM killed at 2Gi during a run of broad queries. Do not run an
all-series query such as `{cluster!=""}`, or a regex on `__name__`, against it.

VictoriaMetrics works out how many series one query may read from its memory limit, so more memory
also lets in bigger queries. Artemis sets `search.maxUniqueTimeseries` by hand, close to the value it
had at 2Gi, to keep the extra memory free. The value in force is `vm_search_max_unique_timeseries`.

vmagent keeps unsent samples in an `emptyDir`, so a new vmagent pod loses them. When a change, or its
revert, restarts both vmagent and VictoriaMetrics, do this on each cluster:

1. Suspend `vm-agent` and `vm-single` before the change reaches the cluster.
2. Check that the running vmagent pod delivers its samples. Read `/metrics` on port 8429 of the pod
   itself, twice, a minute apart. `vmagent_remotewrite_pending_data_bytes` must be 0 both times,
   `vmagent_remotewrite_blocks_sent_total` must rise, and `vmagent_remotewrite_retries_count_total`
   and `vmagent_remotewrite_packets_dropped_total` must not. A queue of 0 is not enough, because a
   block that vmagent is still trying to send has already left the queue. If a check fails, leave
   VictoriaMetrics running, fix the cause and check again.
3. Run `test-ks` for `vm-agent` alone. Given both names, it applies them with no wait between. The
   operator updates the Deployment after the task returns, so wait until a new pod with the new
   settings is Ready and the old pod is gone. Then repeat the check in step 2 on the new pod.
4. Run `test-ks` for `vm-single` alone.
5. Resume both only when the `victoria` artifact holds the change or the revert. An earlier resume
   applies the old revision and restarts both again. `land` waits for this. By hand, follow
   `landing.md` § Step 5.

The `kube-apiserver` scrape drops the histogram buckets that no rule, dashboard, badge or autoscaler
reads (the `drop` regex in `kube/base/observability/victoria/agent/vmservicescrape.yaml`). Their
`_sum` and `_count` stay. If a new dashboard needs one of those buckets, take its name out of the
regex first. `apiserver_request_duration_seconds_bucket` stays, because two dashboards use it.

VictoriaMetrics does not scrape itself (`selfScrapeInterval` is not set). vmagent already scrapes it
as `job="victoria-metrics-server"`, and the self-scraped copy has no `cluster` label.

### One cluster per reader

The Artemis store is meant to hold the series of more than one cluster. Most rules and badges do not
select a cluster, so `vmalert` and `kromgo` add the filter `{cluster=~"<cluster>|"}` to their
VictoriaMetrics URL as `extra_filters`:

- `vmalert`: `datasource` and `remoteRead`. A wrong `remoteRead` filter makes alerts with a `for`
  lose their start time on restart.
- `kromgo`: `KROMGO_PROMETHEUS_URL`.

Hestia is one machine, not a Kubernetes cluster, but its data carries `cluster="hestia"` so that you can
pick it on its own. It has no `vmalert`, so the Artemis `vmalert` also reads `hestia`. The patch in
`kube/clusters/artemis/apps/observability/victoria/alert/kustomization.yaml` sets that filter. Without
it, most hestia alerts cannot fire, and `HestiaMetricsMissing` fires falsely. `kromgo` does not read
hestia, because no Artemis badge uses its data.

The empty alternative keeps series with no `cluster` label, such as the `Watchdog` state and the
`manga_watcher_*` metrics. Data that another cluster sends must always carry the `cluster` label of
that cluster, or every reader on Artemis sees it. The label names the cluster that collects the data:
the Artemis scrape of the Frostlink Gatus stays `cluster="artemis"`, because the Artemis badges use it.

Grafana has one datasource per cluster, all on the same store. Each sets the filter in
`customQueryParameters`:

- `prometheus` (the default): Artemis and hestia, plus series with no `cluster` label. It includes
  hestia because the disk dashboard is fixed to this datasource.
- `prometheus-frostlink`: only `cluster="frostlink"`. Pick it in a dashboard that has a datasource
  menu. Some dashboards have panels fixed to `prometheus`, so they never show Frostlink. Keep a name that
  sorts after `prometheus`: when the saved datasource of a dashboard matches nothing, Grafana picks
  the first one by name.
- `prometheus-hestia`: only `cluster="hestia"`.

If Frostlink stops sending, keep these filters until its data expires from the Artemis store. Remove
the `artemis-ingest` ExternalSecret together with the `vm-agent` health check in the Frostlink
`flux-system/base/ks.yaml`, or `vm-agent` fails.

A filtered label lookup with no metric name has to scan every matching series, so
`search.maxLabelsAPISeries` is raised above its default of 1000000. If Grafana label menus fail with
"the number of matching timeseries exceeds", repeat the request with the same time range and filters.
For an estimate of one day, pass the UTC `date` and the same filter to `/api/v1/status/tsdb`. Its
`totalSeries` does not count a longer range.

Some reads still see every cluster: `/api/v1/metadata` ignores the filter, Grafana's
`/api/datasources/proxy` route does not add it, and `vmsingle.dcunha.io` has none.

`prometheus-adapter` has no filter. It reads only `probe_success`, which only Artemis has. Add a
filter there before another cluster sends that metric.

### Private write path from Frostlink

`observability/cluster-ingest` on Artemis is a `VMAuth` that lets Frostlink write to the Artemis
stores. Frostlink sends to `https://artemis-ingest.towonel.svc.cluster.local:8427`, which goes
through the towonel tunnel (edge port 15002).

- The login can only write: `/api/v1/write` for metrics and `/insert/jsonline` for logs.
- `vmauth` sets `cluster="frostlink"` on everything, and replaces any other value.
- The password is generated on Artemis. A PushSecret copies it to the 1Password item
  `cluster-ingest`, field `FROSTLINK_PASSWORD`.
- TLS runs from the client to `vmauth`. `internal-ca-issuer` signs the certificate. A PushSecret copies
  the CA to the 1Password item `cluster-ingest-ca`, field `ca.crt`. Clients must verify against it.
- `vmauth` removes the login before it forwards a request to a store.
- The Frostlink `vmagent` sends to its own store and to Artemis. The Artemis copy uses one queue
  and at most 1 MB/s (`remoteWrite.rateLimit`), because its catch-up traffic after an outage shares
  the tunnel with the public sites. It buffers up to 1 GB, then drops the oldest data.
  `VmagentQueueGrowing` on Frostlink warns before that. `VmagentDataRejected` warns when a store
  answers 400, 409 or 415, because `vmagent` then drops the data. It retries other errors, such as a
  bad login (401), so only `VmagentQueueGrowing` catches those. Neither alert can warn while the
  Frostlink store is down, because `vmalert` reads from it. A `vmagent` pod restart loses the buffer.
  `forceVMProto` stays on for the Artemis copy. Without it, one request that is cut off in the tunnel
  makes `vmagent` use a heavier format (about 2.7 times the traffic) until its pod restarts.
  Keep `queues` set on the local target too: if only one target sets it, the operator writes `0` for
  the other, and `vmagent` then uses one queue.
- The Frostlink store keeps the metrics that the Frostlink rules and badges read, a few whole
  families such as `kopiur_*`, and the alert state that `vmalert` writes. It drops the rest. The list
  is `inlineUrlRelabelConfig` in
  `kube/clusters/frostlink/apps/observability/victoria/agent/kustomization.yaml`. Artemis still gets
  every metric, and keeps it for 14 days. A missing metric gives no error on the cluster: most alerts
  then never fire, and an `absent()` alert always fires. So the `render` workflow runs
  `scripts/check-frostlink-metrics.py`, which fails when a rule or badge reads a metric that is not on the
  list. It does not see rules that are made only on the live cluster.
  A change to the list, or its revert, restarts only `vmagent`. Suspend `vm-agent` first, and do steps 2
  and 3 of § Memory and the dropped apiserver histograms. Leave `vm-single` running. `land` resumes
  `vm-agent`. By hand, do step 5 there for `vm-agent` alone.
- The Frostlink `fluent-bit` sends pod logs with the same `artemis-ingest` Secret, which the `vm-agent`
  Kustomization makes. It has no byte limit. At most 4 connections and a 0.25 CPU limit slow its
  catch-up after an outage. It buffers up to 1 GB on the node, then drops the oldest logs.
  `PodLogsQueueFilling`, `PodLogsDropped` and `PodLogsNotShipping` on Frostlink warn about that. The
  gateway logs include visitor IP addresses.
- `redact.lua` in that `fluent-bit` removes the query string from gateway paths and hides the values
  of URL parameters such as `code`, `state` and `*token`, Home Assistant webhook IDs, bearer
  tokens and the IDs of Flux receivers, both in `/hook/<id>` paths and in the `handling request:`
  lines of notification-controller. It does not find other secrets. It also renames the `_time` and
  `_msg` fields of an app to `app_time` and `app_msg`, so they cannot replace the real ones. If the
  app already uses that name, the new name gets one more `app_` in front.
- That `fluent-bit` does not send its own log, because its errors would fill the queue during an
  outage. Read it with `kubectl logs`.
- fluent-bit does not retry logs that Artemis refuses with a 4xx answer, such as a wrong password.
  `PodLogsDropped` then fires. The exceptions are 408 and 429, which it retries. To send some of the
  refused logs again, fix the cause first. Then delete the position file:

    ```bash
    kubectl debug node/frostlink -n observability --context frostlink --image=busybox:stable -- \
      sh -c 'rm -f /host/var/lib/fluent-bit/tail.db* && ls -A /host/var/lib/fluent-bit'
    ```

    Wait until its debug pod is `Completed`, and check with `kubectl logs` that the list has no
    `tail.db` file. Only then delete the `fluent-bit` pod. If the new pod starts before the file is
    gone, nothing is sent again. The new pod reads the current log file of each container again, so
    some lines arrive twice. Files that already rotated are not sent again. The gateway log can rotate
    within minutes, so its older lines are lost.

- The Talos firewall blocks port 15002 from the internet. Frostlink pods and your own tailnet devices
  can reach it. Do not open it on the OCI security list.

### Moving a Kustomization without losing the operator

`vm-operator` owns the CRDs, and every VM CR goes with them. If a Kustomization stops listing
the HelmRelease, or a Kustomization that listed it is deleted, Flux deletes the HelmRelease, and
helm-controller uninstalls it. The CRDs carry `helm.sh/resource-policy: keep`, but do not rely
on that. To move one of these Kustomizations, put `kustomize.toolkit.fluxcd.io/prune: disabled`
on the objects first (Flux then skips them during prune and finalize), let the new Kustomization
adopt them, and only then delete the old one.

The names suggest a wrong shape. Keep these two facts in mind:

- There is no `VMSingle` or `VMAlertmanager` CR. The metrics store is an ordinary chart workload.
  `kubectl get vmsingle -A --context artemis` returns nothing, and that is correct. `VMAgent`,
  `VMAlert` and `VMAuth` are the only VM operator instance CRs in the cluster.
- Alertmanager is its own app-template HelmRelease (`observability/alertmanager`, StatefulSet
  `alertmanager`). No VM chart bundles it.

### kube-prometheus-stack was here, and left litter

A `kube-prometheus-stack` release ran in `observability` until June 2026. The orphan
VMRules that it left were deleted under
[#2764](https://git.dcunha.io/Exikle/home-infra/issues/2764). The only trace left is its CRDs
(next section). If an object still carries the label
`helm.toolkit.fluxcd.io/name: kube-prometheus-stack`, it is an orphan. Do not look for the
manifest that produces it.

### Where the `monitoring.coreos.com` CRDs come from

The chart name stays in one live file per cluster, and it is not a deployment.
`kube/clusters/<cluster>/bootstrap/helmfile.d/00-crds.yaml` carries a `kube-prometheus-stack`
release that is never installed. It sets its own chart and version, because it has no app. `base`
renders it and keeps `kind: CustomResourceDefinition`. It throws the rest away: a `Prometheus` CR, an
`Alertmanager`, the Deployments, a DaemonSet, both operator webhooks and the PrometheusRules. That one
`yq` filter is the only thing that keeps a second metrics stack out of the cluster.

This step is load-bearing, because nothing that Flux applies installs those CRDs.
`crds.enabled: true` of vm-operator ships the VictoriaMetrics CRDs. Its
`disable_prometheus_converter: false` only makes it watch `ServiceMonitor`, `PodMonitor`,
`PrometheusRule` and `Probe`, which the repo uses everywhere. Only bootstrap registers those kinds.

The CRDs in both clusters are still the CRDs that the dead release applied (field manager
`helm-controller`, `helm.toolkit.fluxcd.io/name: kube-prometheus-stack`). So a Renovate bump on
that chart version changes nothing live on merge. It picks the CRD schemas that the next rebuild, or a
manual run of the CRD pipeline, applies.

## Kubelet / cAdvisor Scraping

Nothing scrapes the kubelet unless we create the scrape. Every other target in this cluster comes
from a `ServiceMonitor` that its own chart ships, and the VM operator converts it. The kubelet has
no chart. The `victoria-metrics-k8s-stack` chart supplies these objects, but this cluster puts
VictoriaMetrics together piece by piece (see the table above). So nobody created them.

Without them, the cluster has no `container_*` metrics at all. It has no
`container_memory_working_set_bytes` and no `container_cpu_usage_seconds_total`. So it has no way
to compute a p95 for any workload. This fault is easy to bring back.

`kube/base/observability/victoria/agent/vmnodescrape.yaml` supplies them, on both clusters. It holds three `VMNodeScrape` objects,
`kubelet`, `kubelet-cadvisor` and `kubelet-resource`, for `/metrics`, `/metrics/cadvisor` and
`/metrics/resource`. The spec follows the `kubelet` block of the `values.yaml` of the upstream
chart. When the spec needs an update, look there.

All three relabel to `job="kubelet"`. The `VMNodeScrape` object names are not job names. So
`{job="kubelet-cadvisor"}` matches nothing, and the scrape looks broken. Query
`container_memory_working_set_bytes{job="kubelet"}`. To make sure that the scrape is alive, run
`count(container_memory_working_set_bytes)`. The Frostlink store drops this metric, so for Frostlink run
the query in Grafana on `prometheus-frostlink`. If the link to Artemis is down, look at the kubelet
targets on the `/targets` page of the Frostlink `vmagent` (port 8429).

RBAC needs nothing. The operator already grants `nodes/metrics` to the VMAgent ServiceAccount.

### Three things in that file that are load-bearing

`honorTimestamps: false`: cAdvisor exports stale timestamps. If vmagent keeps them, they produce
gaps and out-of-order rows. Upstream sets it for the same reason
([VictoriaMetrics#4697](https://github.com/VictoriaMetrics/VictoriaMetrics/issues/4697)).

`labeldrop` of `(id|name)`: These labels are the cgroup path and the container runtime id. Each
container restart gives them a new value. So they fork the series on every restart, and no query
uses them. Upstream drops them. Keep the drop.

`labeldrop` of `extensions_talos_dev_.*|tuppr_home_operations_com_.*|beta_kubernetes_io_.*`: This
one is ours, not upstream's. The blanket `labelmap __meta_kubernetes_node_label_(.+)` above it is
upstream's. On Talos, it brings in labels that change or that copy other labels:

- `extensions.talos.dev/*` carries a version for each system extension (`i915`, `intel-ucode`,
  `kata-containers`, and others). It changes on every Talos or extension bump, and Renovate does
  those bumps often.
- `tuppr.home-operations.com/upgrading`: tuppr adds it at the start of an upgrade and removes it
  at the end.
- `beta.kubernetes.io/*` copies the stable `kubernetes.io/*` labels.

Each change of a label forks every container series on that node into a new series. The labels
`node` and `instance` already carry the node identity, and you can join node attributes from
`kube_node_labels`. The configuration keeps stable node labels on purpose (`topology_*`,
`node_kubernetes_io_gpu*`, `bgppolicy`). It drops only the label families that change or that
copy others.

### Cost

cAdvisor adds tens of thousands of series. If that becomes a problem, drop unused cAdvisor metric
families in `metricRelabelConfigs`. Do not shorten retention. To measure again, run:

```bash
kubectl port-forward -n observability svc/victoria-metrics-server 18428:8428 --context artemis
curl -s 'localhost:18428/api/v1/query?query=sum(vm_cache_entries{type="storage/hour_metric_ids"})'
```

## prometheus-adapter is a cluster-wide dependency, not an observability nicety

`observability/prometheus-adapter` backs the `v1beta1.external.metrics.k8s.io` APIService. It is
the only provider of it. Every `components/zeroscaler` HPA scales on an `External` metric. For the
current set, which spans more than one namespace, run
`grep -rln 'components/zeroscaler' kube/clusters/artemis/apps/`.

```text
probe_success{job="blackbox-tcp"}  →  target value 1  →  minReplicas 0 / maxReplicas 1
```

So the wake-up path is a chain. If any link breaks, every zeroscaled app stays at zero replicas at
the same time:

```text
blackbox-exporter → vmagent → victoria-metrics-server → prometheus-adapter → HPA → Deployment
```

`prometheus-adapter` reads `http://victoria-metrics-server.observability.svc.cluster.local` on port
8428 (`prometheus.port` in its HelmRelease). Nothing else shows it. It has no route and no
dashboard. The alert `KubeExternalMetricsAPIUnavailable` fires when the APIService goes `False`. To
diagnose a cluster-wide "everything in media is down", run:

```bash
kubectl get apiservice v1beta1.external.metrics.k8s.io --context artemis
kubectl get hpa -A --context artemis
```

`AVAILABLE=False` on that APIService, or `<unknown>/1` in the HPA `TARGETS` column, means that the
adapter is the fault, not the apps. See `.agents/references/media-stack.md` § Scale-to-zero.

### blackbox-exporter must never run BestEffort

It is the head of that chain, and one pod serves the whole cluster. With no resource requests, it
ran BestEffort. CPU contention on a busy node starved its probe goroutines, and it missed its own
liveness probe. That took `probe_success` with it, and every scale-to-zero app went idle at once.
So the HelmRelease sets CPU and memory requests (a guaranteed share). It sets no CPU limit on
purpose, so the exporter can still burst through a probe sweep without throttling. Do not add a
CPU limit back.

The `icmp` Probe lists the Talos nodes by IP: `talos-cp-01` to `03` (`10.10.99.101` to `.103`),
and `talos-w-01`, `talos-w-02` and `talos-gpu-01` (`.201` to `.203`). It also lists the standalone
host `hestia` (`.204`). The `tcp` Probe checks the TrueNAS NFS port.

## Other observability workloads worth knowing exist

These workloads are easy to mistake for something else:

| App                 | What it is                                                                                                                                                          |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `siren`             | Alertmanager web UI at `alertmanager.dcunha.io` (internal). Reads the shared Alertmanager. Holds no state of its own                                                |
| `gatus-sidecar`     | Gatus with no page of its own. It checks the home apps and pushes the results to Frostlink, which serves `status.dcunha.io`. See `status-page.md` § Home reports in |
| `blackbox-exporter` | Probe target for `VMProbe` `https`/`icmp`/`tcp`. Also the wake signal for every zeroscaler app                                                                      |

## Alert plumbing (both clusters)

These facts apply to Artemis and Frostlink:

- `VMAlert.selectAllByDefault: true` evaluates every `VMRule`. This includes the ones that
  vm-operator converts from chart-shipped `PrometheusRule`s (kopiur on both clusters, towonel on
  Frostlink). The shared `kube/base/observability/victoria/alert/vmalert.yaml` sets it.
- kube-state-metrics runs with `honorLabels: true` (`kube/base/observability/kube-state-metrics/`).
  Without it, the target labels of the scrape (`namespace=observability`,
  `pod=kube-state-metrics-*`) overwrite the `namespace` and `pod` labels on every `kube_*` metric.
  Then alerts name the exporter, not the broken workload. `KubePodCrashLooping` once pointed at
  kube-state-metrics, but the pod in the crash loop was `matrix/mautrix-whatsapp`.

## Alert-rule choices that look like omissions

| Rule / silence                                                        | Why it is written that way                                                                                                                                                                                                                                                                                                               |
| --------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| No CNPG alert on `cnpg_pg_stat_archiver_seconds_since_last_archival`  | An idle database skips the WAL switch that `archive_timeout` forces. So the metric climbs past `archive_timeout` with nothing wrong. One cluster showed about 32m against a 900s timeout with zero failures. `cnpg_collector_pg_wal_archive_status{value="ready"} > 0` is the direct backlog signal and does not fire on a quiet cluster |
| `SmartDeviceMediaErrors` uses `delta()`, not `increase()`             | `smartctl_device_media_errors` is a gauge. `increase()` applies only to counters                                                                                                                                                                                                                                                         |
| `SmartDeviceAvailableSpareUnderThreshold` compares the two raw values | Both are percentages (spare 100, threshold 10), not 0–1 ratios, so no scaling is needed                                                                                                                                                                                                                                                  |

## Suppressing Bundled Chart Resources

Some charts (for example victoria-logs) always bundle GrafanaDashboards and have no flag to disable
one resource. To remove them, use a HelmRelease postRenderer:

```yaml
postRenderers:
    - kustomize:
          patches:
              - target:
                    kind: GrafanaDashboard
                    name: <dashboard-name>
                patch: |
                    $patch: delete
                    apiVersion: grafana.integreatly.org/v1beta1
                    kind: GrafanaDashboard
                    metadata:
                      name: <dashboard-name>
```

## kromgo Badge Metrics

The path is `/badges/<id>`, not `/<id>`. A bare `https://kromgo.dcunha.io/cluster_pod_count` returns
`404 page not found`. `https://kromgo.dcunha.io/badges/cluster_pod_count` returns the SVG. The root
path serves a gallery page that prints a Markdown snippet for each badge. Open it, and do not guess
an id.

To list the ids, run
`grep -n 'id:' kube/clusters/artemis/apps/observability/kromgo/app/resources/config.yaml`.

| Wrong (and what older docs said) | Right                |
| -------------------------------- | -------------------- |
| `cluster_age_days`               | `cluster_birth_age`  |
| `cluster_uptime_days`            | `cluster_uptime_age` |
| `https://kromgo.dcunha.io/<id>`  | `…/badges/<id>`      |

`?format=json` on the same path returns `{id,title,value,color,result}`. Use it to script a check,
so that you do not have to parse SVG.

kromgo renders the SVG itself. The repo README embeds those URLs directly
(`![Age](https://kromgo.dcunha.io/badges/cluster_birth_age)`), not shields.io endpoint URLs. The
camo proxy of GitHub caches a direct SVG for a long time. On GitHub mirrors, treat badge values as
approximate, and read live values from `?format=json`.

The badges that come from Gatus (`core_*`) depend on the Gatus of Frostlink, which
`vmstaticscrape.yaml` scrapes. `renovate_status` reads `kube_job_status_succeeded` in
`kube-system`. If its source stops reporting, each badge goes stale with no warning. The badge keeps
the colour of the last scraped value.

## Scrape coverage — where the holes are

When `up == 0` returns nothing, every target that vmagent knows is healthy. But the healthy
targets are only the targets that exist. A namespace can run workloads that export metrics that
nobody collects. Then the alert rules that those workloads ship can never fire. Before you trust an
alert in a namespace, find out whether anything scrapes the namespace at all:

```bash
kubectl get vmservicescrape,vmpodscrape -n <namespace> --context artemis
```

### atlas and pantheon

`vm-agent` on Artemis scrapes node-exporter (`:9100`) and smartctl-exporter (`:9633`) on both hosts,
as `instance=atlas` and `instance=pantheon`. On atlas, both are custom apps in
`terraform/stacks/truenas/apps.tf`. On pantheon, both are systemd services from `ansible/roles/`
(`ansible.md` § Exporters on pantheon). On atlas, smartctl-exporter must run as root. It has only
`SYS_RAWIO` and the disk devices, but that can still allow raw SCSI commands. As `nobody` it still answers and
counts the disks, but gives no health data, so `TargetDown` does not fire. `SmartDataMissing` catches
that. It does not catch a disk that stops answering later, because the exporter keeps the last good
values, or a disk that drops out of the scan.

`SmartScsiDiskFailing` starts at 100 grown defects because two old disks in pantheon have a few that
do not increase. It uses lifetime counts, so it fires until the disk is replaced.

### CRS309 switch

`observability/mktxp` on Artemis reads the CRS309 over its encrypted API (`api-ssl`, port 8729), as
`instance=crs309`. The read-only login is in `terraform/stacks/mikrotik/exporter.tf` and works only
from the Artemis node addresses, so add a new node there. Keep SNMP off: RouterOS from 7.20 and before
7.23.3 has a buffer overflow in it (CVE-2026-88464).

mktxp pins the API certificate of the switch (`tofu-api`) in `crs309-certificate.txt`. The
certificate names the old address of the switch, so only the hostname check is off. If the
certificate changes, replace the file, or `MikrotikUnreachable` fires. `/health` does not check the
switch.

`MikrotikPortDown` covers the four ports in use (1, 2, 7 and 8). When you start or stop using a port,
change the port list in the rule. mktxp adds the comment of a port to its name in brackets.
`MikrotikPortSlow` compares with the last 7 days, so it clears after 7 days at the lower speed.

The port alerts that count use `increase_prometheus`. Plain `increase` can count the starting value of
a new series as new drops.

### A chart that ships rules and scraping behind separate flags

Some charts turn on their alert rules and their scraping with separate flags. The rules then
render and never fire. A typical chart renders its PrometheusRule whenever the
`monitoring.coreos.com/v1` CRD exists, but it keeps `metrics.enabled` and
`metrics.serviceMonitor.enabled` off. Every expression then queries a metrics server that the same
chart turned off. `kubectl get vmrule` looks healthy, but the rules do nothing. Before you trust an
alert that a chart ships, look at both flags.

The job label is the Service name. vmagent names service-scrape jobs after the Service. If a
`jobLabel:` names a label that the Service does not carry, vmagent ignores it with no warning, and
the job falls back to the Service name. To see the real job names, run `count by (job) (up)`.

### Finding the next dead alert

An alert whose metric has no scrape source produces no series. So compare the metric names in every
rule against the names that VictoriaMetrics knows:

```bash
kubectl port-forward -n observability svc/victoria-metrics-server 18428:8428 --context artemis &
export LC_ALL=C
comm -23 \
  <(kubectl get vmrule -A --context artemis -o json | jq -r '.items[].spec.groups[].rules[].expr' \
      | grep -oE '\b[a-z_][a-z0-9_]*_[a-z0-9_]+\b' | sort -u) \
  <(curl -s localhost:18428/api/v1/label/__name__/values | jq -r '.data[]' | sort -u)
```

`LC_ALL=C` is required, because `comm` rejects the collation of the default locale. The output
holds more than metric names. Label names (`pool_name`, `code_verb`), label values (`min_spacing`,
`window_missed`) and PromQL keywords with more than one word (`clamp_max`, `group_left`) all have
the same shape. Read the output as a list of candidates, not a verdict. A block of names from one
`<subsystem>_*` family is the real signal. The names of a removed operator once formed such a
block. Single names usually belong to families that do not exist on this cluster, and their rules
come from vendored rule sets.

## chaski Notification Templates

`kube/base/observability/chaski/app/helmrelease.yaml` renders every Pushover
notification. Four payload shapes share the `critical`, `warning` and `info` routes. `route-title`,
`route-message` and `route-url` send each shape to its templates in this order. TrueNAS has its own
route (see TrueNAS alerts below):

| Discriminator       | Sender                       | Templates   |
| ------------------- | ---------------------------- | ----------- |
| `payload.alerts`    | Alertmanager                 | `alert-*`   |
| `payload.eventType` | Sonarr / Radarr              | `arr-*`     |
| `payload.skill`     | hermes cron skills           | `hermes-*`  |
| (none)              | ad-hoc `{title,message,url}` | passthrough |

The order is load-bearing. The dispatch checks `skill` third. So an Alertmanager or arr payload
that also carries a `skill` key still takes its own branch. To add a sender to these routes, add a
branch at the end. Never reorder the existing ones.

### TrueNAS alerts

TrueNAS has no generic webhook, so `terraform/stacks/truenas/alerts.tf` uses its Slack service. That
posts `{"text": ...}` to `https://alertmanager.dcunha.io/hooks/truenas`. The Alertmanager HTTPRoute
sends only that exact path to chaski, where the `truenas` route has its own message template. The
Slack service cannot send a token, so the path is open on the LAN, like the Alertmanager POST.
TrueNAS does not retry, so an alert that starts while Artemis is down is not sent.

Alert text is cut to 200 characters and then HTML-escaped, so that `<root@pantheon>` is not lost as a
tag. Escaping makes it longer. The `critical`, `warning` and `info` routes set `overflow: split`, so a
message over Pushover's 1024 characters arrives as several numbered messages.

### Why the hermes branch is shaped the way it is

The hermes cron skills are LLM jobs. Today only `cluster-health` runs. The template still maps the
retired `readme-sync` slug. When the skills wrote their own HTML message bodies, every run produced
a slightly different layout: different labels, a different order, and sometimes raw markdown. The
fix is a strict split. The skill supplies data, and chaski
supplies the format. The skill POSTs `{skill, status, summary, stats{}, items[], url}` and nothing
else.

These results are on purpose:

- The title contains no payload text at all. `hermes-name` maps the skill slug to a fixed display
  name, and `hermes-status` maps the status to one of four fixed tokens. So the title is one of a
  small closed set, and nobody can inject text into it. Pushover never renders HTML in titles, so
  tags must stay out of the title.
- Every value from the model passes through `hermes-text`, `hermes-word`, `hermes-slug` or
  `hermes-num`. These apply `default` → `toString` → `trunc` → `html`. The `html` escaper is the
  text/template builtin. sprout has no equivalent, and `escapeHTML` and `htmlEscape` are not
  defined. Without the escaper, a stray `<` in a PR title breaks the `format: html` rendering of
  Pushover.
- The template checks the type of `stats` and `items` with `kindIs` before use. `dig` and field
  access both fail when a key holds the wrong type (for example `stats` as a string). If the render
  fails, chaski drops the notification. That is the case where you most want to hear from the job.
  The checks change a malformed value to an empty dict or list, so a degraded notification still
  arrives.
- Each field has its own length limit. There is no global limit, because truncating the composed
  body can cut a tag in half. The worst case (every field at its maximum, 12 items) renders at 861
  chars. The limit of Pushover is 1024.
- `hermes-url` drops anything that does not start with `https://`. So a hallucinated `javascript:`
  or internal URL never reaches the action button of the notification.
- An unknown skill slug renders an `Unknown Skill` frame and does not fail. If a new skill does not
  add its rows, it still notifies. The notification is visibly wrong, not silent.

### Changing a template

Before you commit, make sure offline that the template works. chaski checks how its snippets
connect at boot. So a typo in a `{{ template }}` name takes the whole deployment down:

```bash
podman run --rm -v "$PWD:/c:z" ghcr.io/home-operations/chaski:latest \
  validate -c /c/chaski.yaml --payload /c/sample.json --route warning
```

`chaski.yaml` is `spec.values.config`, taken out of the HelmRelease, with the apprise URL replaced
by `json://localhost/`. Render a sample for all four payload shapes. All shapes share one dispatch
template, so a hermes edit can break the alertmanager output.
