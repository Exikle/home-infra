# Reference: Planned shutdown and start-up — home-infra

Use this file to turn the home hardware off on purpose, for example for a power cut that you know
about or for work on the rack. It covers Artemis, `pantheon`, `hestia` and `atlas`.

**Nobody has run this procedure yet.** On 2026-12-30 only the read-only checks and a dry run of the
drain were tested. Steps 2 to 6 of the shutdown and all of the start-up are untested. They come from
the repo, the CloudNativePG docs and the Talos source. Fix this file after the first real run.

The user runs the steps that change something. The guards block an agent from most of them.
Run the commands from `kube/clusters/artemis` in the main checkout, unless a step says otherwise.
Keep `--context artemis` in every command. Frostlink also has a `postgres-19`, and without the
context a command from the wrong folder can stop Frostlink.

## What makes the order important

- **Postgres stops first, while everything else still runs.** On shutdown it sends its last WAL to
  Garage on `atlas`, through `edge-gateway`. If the gateway is already gone, Postgres can wait up
  to 30 minutes (`stopDelay`).
- **Flux cannot wake Postgres.** Flux pulls from `registry.dcunha.io`. That is `apoci`, and
  `apoci` needs Postgres. So you wake Postgres by hand.
- **Flux removes the hibernation annotation.** Suspend `database/postgres-cluster` first. The other
  Kustomizations can keep running.
- **Volumes must be unmounted before a control plane stops.** The three control planes hold every
  replica. A mounted volume that loses quorum goes read-only (`storage.md` § miroir `quorum: freeze`).
- **`atlas` stops last and starts first.** It holds the backups, the media and the Forgejo packages.
- **Dragonfly keeps nothing on disk.** Its sessions, caches and queues are lost. This is expected.

## Frostlink stays on

Do not shut Frostlink down. It is not in the house. While `atlas` or Artemis is off, its Postgres
cannot archive WAL to Garage, so WAL collects on its 10Gi data volume. On 2026-12-30 it made about
2.4 GiB each day. For an outage of more than two days, look at the free space each day. Run these
from `kube/clusters/frostlink`, then go back to `kube/clusters/artemis`. The first one prints the
name of the primary. Use that name in the second one:

```bash
kubectl --context frostlink get cluster.postgresql.cnpg.io -n database postgres-19 -o jsonpath='{.status.currentPrimary}'
kubectl --context frostlink exec -n database postgres-19-1 -c postgres -- df -h /var/lib/postgresql/data
```

From home, the route to Frostlink needs the UCG router to be on. The public sites that Artemis serves
go down, and Gatus on Frostlink pages because the `core/artemis` heartbeat stops.

## Shut down

### 1. Check that it is safe to start

Pull the main checkout now and keep this file open locally. Step 4 takes down `git.dcunha.io` and the
gateway that serves the AI models, so you cannot ask an agent for help after that.

```bash
kubectl --context artemis get nodes
kubectl --context artemis get kustomization -A -o json | jq -r '.items[] | select(.spec.suspend == true) | "\(.metadata.namespace)/\(.metadata.name)"'
kubectl --context artemis get miroirvolumes -A -o json | jq -r '.items[] | select(.status.phase != "Ready") | .metadata.name'
kubectl --context artemis get cluster.postgresql.cnpg.io -n database postgres-19
```

All six nodes are `Ready`, the next two commands print nothing, and Postgres is healthy. If not, fix
that first.

### 2. Take fresh backups

1. Run `mise run //kube/clusters/artemis:snapshot-pvc`. It does not wait. Look at the result with
   `kubectl --context artemis get snapshots.kopiur.home-operations.com -A --sort-by=.metadata.creationTimestamp`.
   Each new one must be `Succeeded`.
2. Take a Postgres backup. This command works in fish and bash:

    ```bash
    echo '{"apiVersion":"postgresql.cnpg.io/v1","kind":"Backup","metadata":{"generateName":"before-shutdown-","namespace":"database"},"spec":{"cluster":{"name":"postgres-19"},"method":"plugin","pluginConfiguration":{"name":"barman-cloud.cloudnative-pg.io"}}}' | kubectl --context artemis create -f -
    ```

    Wait until `kubectl --context artemis get backups.postgresql.cnpg.io -n database` shows it as `completed`.

3. Back up the Forgejo database on hestia. It uses the same gateway, so it cannot do this later:
   `ssh exikle@10.10.99.204 sudo systemctl start postgresql-barman-backup.service`.
   It waits until the backup is done. No output and no error means that it worked.
4. Save etcd outside the repo. The file contains cluster secrets, so delete it after the start-up:
   `talosctl -n 10.10.99.101 etcd snapshot ~/etcd-before-shutdown.db`

### 3. Put Postgres to sleep

```bash
mise run //kube/clusters/artemis:suspend-ks database postgres-cluster
kubectl --context artemis get kustomization -n database postgres-cluster -o jsonpath='{.spec.suspend}'
```

The last command must print `true`. If it does not, stop here, because Flux would wake Postgres again.
Then run:

```bash
kubectl --context artemis annotate cluster.postgresql.cnpg.io postgres-19 -n database --overwrite cnpg.io/hibernation=on
kubectl --context artemis get cluster.postgresql.cnpg.io postgres-19 -n database -o jsonpath='{.status.conditions[?(@.type=="cnpg.io/hibernation")].message}'
```

Repeat the last command until it prints `Cluster has been hibernated`. Apps that use the database
show errors from now on. Do not delete the Postgres pods to make this faster.

### 4. Stop the apps

This cordons all six nodes and removes every pod except DaemonSets and miroir.
`--disable-eviction` is necessary, because no other node can take the pods and the disruption
budgets would block the drain forever. Use it only here.

```bash
kubectl --context artemis drain -l kubernetes.io/os=linux --pod-selector='app.kubernetes.io/name!=miroir' --ignore-daemonsets --delete-emptydir-data --disable-eviction --timeout=20m
talosctl -n 10.10.99.101,10.10.99.102,10.10.99.103,10.10.99.201,10.10.99.202,10.10.99.203 mounts | grep drbd
```

Continue only when the second command prints nothing and shows no error. If a volume stays mounted,
find its pod. The `tuppr` pods can come back. They have no volumes, so ignore them.

### 5. Stop the nodes

Stop the workers first. Each command asks for confirmation. The task skips the Talos drain, because
step 4 did it.

```bash
mise run //kube/clusters/artemis/talos:shutdown-node talos-w-01
mise run //kube/clusters/artemis/talos:shutdown-node talos-w-02
mise run //kube/clusters/artemis/talos:shutdown-node talos-gpu-01
```

Wait until all three are off (`qm list` on `pantheon`, `root@10.10.99.104`). Then stop the control
planes:

```bash
mise run //kube/clusters/artemis/talos:shutdown-node talos-cp-01
mise run //kube/clusters/artemis/talos:shutdown-node talos-cp-02
mise run //kube/clusters/artemis/talos:shutdown-node talos-cp-03
```

`kubectl` stops working when the second control plane goes down. That is normal.

### 6. Stop the hosts

1. `pantheon` (`root@10.10.99.104`): run `shutdown -h now`. Proxmox stops the Windows VM itself.
2. `hestia` (`ssh exikle@10.10.99.204`): shut down the Home Assistant VM as in `hestia.md`
   (`incus exec haos -- ha host shutdown`). When `incus list` shows it as `STOPPED`, run
   `sudo systemctl poweroff`. Forgejo stops with it.
3. `atlas` (`10.10.99.100`): shut it down from the TrueNAS UI, last.

## Start up

### 1. Start the hosts

1. Start the network equipment, then `atlas`. Wait until
   `curl -s -o /dev/null -w '%{http_code}' http://10.10.99.100:3903/health` prints `200`.
2. Start `hestia`. The Home Assistant VM and Forgejo start at boot.
3. Start the three control planes. Wait until `kubectl --context artemis get nodes` shows all three as
   `Ready`. If it gives no answer after a few minutes, see "No answer from `kubectl`" below.
   Do not go on with only two. miroir replaces the copies of a node that was off for 6 hours
   (`autoEvictAfter`), and the node then needs a full resync. The 6 hours count from the shutdown, so
   after a long outage this can start at once.
4. Start `pantheon`. Its three Talos VMs start at boot. Wait until all six nodes are `Ready`.

The nodes still show `SchedulingDisabled`. Talos removes only a cordon that it made itself.

**No answer from `kubectl`, or the workers do not join.** `artemis.dcunha.io` needs a working Cilium,
and `cilium-operator` stays `Pending` while the nodes are cordoned. Ask one control plane directly:

```bash
kubectl --context artemis --server https://10.10.99.101:6443 get nodes
kubectl --context artemis --server https://10.10.99.101:6443 get pods -n kube-system -o wide
```

If this answers, all three control planes are `Ready`, and `cilium-operator` is `Pending`, let the
control planes run pods. They get crowded and some pods stay `Pending` until the workers join. That is
expected.

```bash
kubectl --context artemis --server https://10.10.99.101:6443 uncordon talos-cp-01 talos-cp-02 talos-cp-03
```

### 2. Let pods run, then check the volumes

```bash
kubectl --context artemis get pods -n miroir-system
```

Repeat it until all six `miroir-agent` pods are `Running`. The `miroir-controller` pods can still be
`Pending`. Then let every node run pods:

```bash
kubectl --context artemis uncordon -l kubernetes.io/os=linux
```

Wait until two `miroir-controller` pods are `Running`. Ignore old stopped ones. Only a running
controller can report a volume as `Ready`, so the next check means nothing before that.

Repeat this check until it prints nothing, then go on:

```bash
kubectl --context artemis get miroirvolumes -A -o json | jq -r '.items[] | select(.status.phase != "Ready") | .metadata.name'
```

### 3. Wake Postgres

```bash
kubectl --context artemis rollout status deployment -n cnpg-system cnpg-cloudnative-pg
kubectl --context artemis rollout status deployment -n cnpg-system plugin-barman-cloud
```

When both say `successfully rolled out`, wake it:

```bash
kubectl --context artemis annotate cluster.postgresql.cnpg.io postgres-19 -n database --overwrite cnpg.io/hibernation=off
kubectl --context artemis get cluster.postgresql.cnpg.io -n database postgres-19
```

Wait for `Cluster in healthy state` with 2 of 2 ready. Many apps restart until then.

### 4. Give Postgres back to Flux

```bash
kubectl --context artemis rollout status statefulset -n fediverse apoci
mise run //kube/clusters/artemis:sync-flux ocirepo flux-system
kubectl --context artemis get ocirepository -n flux-system flux-system
```

When the `OCIRepository` is `Ready`, resume Postgres. Do not skip this. A suspended
`postgres-cluster` gets no updates.

```bash
mise run //kube/clusters/artemis:resume-ks database postgres-cluster
```

### 5. Check the result

```bash
kubectl --context artemis get kustomization,helmrelease -A | grep -v True
kubectl --context artemis get pods -A | grep -vE 'Running|Completed'
```

A header line is normal. A failed pod of an old cron job can show up too. After more than about 30
hours off, `CNPGBackupTooOld` can warn until the next nightly backup finishes.

A Kustomization that is still suspended can look healthy. This must print nothing:

```bash
kubectl --context artemis get kustomization -A -o json | jq -r '.items[] | select(.spec.suspend == true) | "\(.metadata.namespace)/\(.metadata.name)"'
```

`k8tz` gives each new pod the local time zone. A pod that started before `k8tz` runs in UTC, so its
schedules are wrong. This lists those pods. Restart the owner of each one with
`kubectl --context artemis rollout restart -n <namespace> <kind>/<name>`:

```bash
kubectl --context artemis get pods -A -o json | jq -r '.items[] | select(.metadata.namespace != "kube-system" and .metadata.namespace != "k8tz" and .metadata.annotations["k8tz.io/injected"] != "true") | "\(.metadata.namespace)/\(.metadata.name)"'
```

- Look for the `MiroirVolumeReadOnly` alert. If it fires, follow `storage.md`.
- Open `status.dcunha.io`, `git.dcunha.io` and one media app.
- Make sure that the next nightly Postgres backup is `completed` on both clusters.
- Delete `~/etcd-before-shutdown.db`.

## Stop halfway

Before step 5 of the shutdown, you can go back. Run steps 2 to 4 of the start-up.

After an unplanned power cut, Postgres is not hibernated and the nodes are not cordoned. Start the
hosts in the same order, then go to step 5 of the start-up. The UPS batteries are dead
(`hardware.md`), so a power cut gives no time for this procedure.
