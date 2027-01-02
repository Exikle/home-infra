# Artemis T3 Code pilot

Do not land the intermediate commits on their own. This is one worker, not a pool: T3 keeps SQLite, peer identity and the operator's checkout on a retained 20 GiB claim. `Recreate` avoids sharing the claim between T3 pods. kopiur backs the claim up every hour to Garage on atlas, the only backup copy. The backup holds everything on the claim: T3 access tokens, chat history and the clones in `/data/work`, including private `dotfiles`. `restore-pvc` keeps files that are newer than the snapshot, and a stale SQLite `-wal` or `-shm` file can damage the restored database. For an exact copy, stop the app and use `kopiur restore --enable-file-deletion`.

## Creation and rollout order

After owner approval, follow this order. Keep the HelmRelease unsuspended when landing. A missing item, invalid digest or suspended release can leave Flux NotReady and raise a critical alert.

1. Commit the review fixes. The main-gateway alert fix can land on its own; do not land the pilot in pieces.
2. Confirm the Codex login has no API key, paid credits or overage, and that extra usage is off on the Claude account. The gateway cannot enforce either. See [model access](#model-access). Stop if this cannot be confirmed.
3. Put `ssh_config`, `known_hosts`, `opencode.json`, `AGENTS.md`, `lead.md`, `plugins/lead-prompt.js`, `plugins/helper-guard.js`, `prove.sh` and a README in the private source repo `Exikle/t3-artemis`. The `Dockerfile` and `docker-bake.hcl` belong in `nightport/containers` under `apps/t3-artemis`, following the Dogear pattern. The source fetch is read-only. Do not bake credentials, the source checkout or other private code into the image or its layers.
4. Create the separate private work repo `Exikle/t3-artemis-pilot` with Actions off and direct pushes to `main` disabled. Keep it free of sensitive code, secrets and dependencies. Tests use only Node or Python built-ins. Confirm outsiders cannot list or clone either private repo.
5. Register a dedicated non-interactive deploy key on `Exikle/t3-artemis-pilot`, read-only. Never add it to `Exikle/t3-artemis` or a user account, or with write access to any repo. See [Real repos](#real-repos).
6. Prepare both Artemis 1Password items before Flux sees the pilot manifests:
    - `t3-artemis-models/API_KEY`: the dedicated model key for the isolated gateway.
    - `t3-artemis-forgejo/SSH_PRIVATE_KEY`: the deploy key's private half, including its final newline. The pod mounts it read-only, root-owned and group-readable by GID 1000; it is not an environment variable or a file on the PVC.
7. Build from the containers entry and run `prove.sh` from the private source checkout against the local image. Release `git.dcunha.io/nightport/t3-artemis:0.1.18` through `nightport/containers`. Verify a clean client can pull without credentials. Pin the published digest, not the local image ID. Only the image is public; the two repos and the T3 service stay private.

8. Rebase onto current `origin/main` before testing or landing.
9. In the supervised live test, reconcile `cortex/agentgateway-t3-artemis` first, then `cortex/cliproxyapi`, then `cortex/t3-artemis`. Verify ExternalSecrets, the deployment, the retained `miroir` claim, UID/GID 1000 and the absence of a Kubernetes token. Check the environment ID and checkout survive restart. Verify LAN TLS and WebSockets through `network/internal-gateway` only; a non-gateway pod must not connect to 3773. Verify the worker reaches only the named Git and model endpoints and the `t3-artemis-tailnet` pod, on their specified ports. Check admin SSH, Memini, Kubernetes, shared Envoy/agentgateway and internet egress are denied. Run the model and Git access checks before enabling real work, then land the pilot resources together. Pair from arcana in a private operator session only after an isolated turn works, using the narrowest peer access that permits the task. Remote worktrees start from that host's default branch; keep unpublished work local.

## Git access

HTTPS Git URLs for `git.dcunha.io` are rewritten to SSH. SSH resolves `forgejo-ssh.external-endpoints.svc.cluster.local`, a selectorless headless Service with an external EndpointSlice. Cilium treats `toServices` for a selectorless Service as CIDRs derived from its EndpointSlices. Use a fixed `10.10.99.24/32` on TCP 22 so changing the endpoint or its DNS does not expand access. The worker also allows the exact DNS query to CoreDNS. Git does not go through edge. Hestia serves Git-only public-key SSH as `git` on that address; admin SSH is on `10.10.99.204:22`. See [Hestia's Forgejo notes](hestia.md#forgejo).

The Ed25519 pin comes from Hestia's committed [Comin SSH pin](../../nix/hosts/hestia/configuration.nix), also present in arcana's existing trust for both names. Strict checking fails closed if the host key changes. Commits default to `T3 Artemis Pilot Bot`, not the owner's identity.

The worker's key is read-only on every repo, the pilot included. Send `read_only: true` when adding it through the API and read it back: a missing value means write access.

Do not give it a write key, even on a private repo with Actions off. In Forgejo 17.0.4 a write deploy key acts as the repo owner:

- A pushed commit message that names `owner/repo#1` posts on that issue as the owner, public repos included.
- A push option can make a private repo public. Branch protection does not stop it.
- With Actions on, a pushed branch can bring its own workflow and read the repo and owner secrets.

Before approving tasks, verify clone and tests, that a branch push to the pilot is refused, and that the key cannot read any private repo except the pilot and `dotfiles`.

## Real repos

`Exikle/home-infra`, `Exikle/dotfiles`, `nightport/containers`, `nightport/forgejo-workflows`, `nightport/renovate-config` and `nightport/mise-config` are cloned in `/data/work` and added as T3 projects. All six use the pilot's key, registered on each repo as the read-only deploy key `t3-artemis read-only`. Forgejo refuses a push to any of them.

To remove one repo, save any unlanded diffs, then run `t3 project remove --force <project>`, which deletes its chats. Delete its worktrees under `/data/.t3/worktrees`, its clone and its deploy key, in that order.

The worker cannot push finished work. In its worktree, run `git add -N .`, then `git diff --binary <base>`, where `<base>` is the commit it started from. This includes new files and commits. Apply the patch in a worktree on arcana, then review, test and land it there. Tested on 2026-12-26 with one uncommitted docs edit: the file matched on both machines.

## Update the worker

A new image, chart or pod setting can restart the worker, which stops its chats and can change its databases. Work from `kube/clusters/artemis` in a worktree, on arcana.

1. Before any merge under `apps/t3-artemis` in `nightport/containers`, keep the live image. The merge reuses the version tag, and the registry drops a digest with no other version tag. Save a copy with `mise exec -- crane pull --format=oci git.dcunha.io/nightport/t3-artemis@<live digest> <new empty folder>`. Then give the digest its own unused tag, such as `0.1.18-opencode-<version>`, with [Log in to write packages](#log-in-to-write-packages) and `crane tag <image>@<live digest> <tag>`. After the release, check that the old digest still resolves with `crane digest`.
2. Prove the published image with `prove.sh` and pin its digest.
3. Check that no chat is active on Artemis: `t3_thread_list` with its `environmentId`, `allProjects: true`, `includeSubagents: true` and statuses `preparing`, `queued`, `starting`, `running` and `waiting` must give `total: 0`.
4. Take a snapshot that retention cannot remove: `mise exec -- kopiur --context artemis snapshot now -n cortex --policy t3-artemis --name <name> --pin --wait`. It must end `Succeeded`. Repeat step 3.
5. Run `mise run //kube/clusters/artemis:test-ks cortex t3-artemis`. Add `t3-artemis-tailnet` if its files changed.
6. Wait until the pod is replaced: `rollout status` can answer for the old pod while Helm is still upgrading. Check the running digest, `opencode --version`, the environment ID, the plugins in `opencode.log`, both links, one new chat turn and one turn in an old chat.
7. Commit, then run `mise run --yes //:land <branch> artemis:cortex/t3-artemis`, naming every Kustomization you tested. This resumes them. If you went back before landing, there is nothing to commit: undo every edit, then run `mise run //kube/clusters/artemis:resume-ks cortex <name>` once for each Kustomization you tested, including `t3-artemis-tailnet`.

### Log in to write packages

arcana's default registry login cannot write packages. The `fjo` login can. Run this in bash on arcana, and keep the login in a temporary folder:

```bash
export DOCKER_CONFIG=$(mktemp -d)
fjo auth token --host git.dcunha.io --login Exikle | mise exec -- crane auth login git.dcunha.io -u Exikle --password-stdin
# run the crane tag or crane push here
rm -rf "$DOCKER_CONFIG"; unset DOCKER_CONFIG
```

### Go back

First check that the old digest still pulls: if it cannot start, Helm can put the new image back. If it is gone, push the saved copy first with `crane push <folder> <image>:<new unused tag>`, never a version tag. Check that it prints the old digest. This needs the [login that can write packages](#log-in-to-write-packages).

If the worker is down, step 3 cannot run. Skip it, and expect any active chats to be lost.

If the databases are fine and the old version can open them, put the old digest, chart version and settings back and repeat steps 3 to 7.

If a database is damaged, or the old version cannot open it, do not use `restore-pvc`: it resumes Flux before the old digest is back. These steps remove everything written since the snapshot, including unlanded work, and nobody has rehearsed them:

1. Repeat step 3 above. Run `mise run //kube/clusters/artemis:suspend-ks cortex t3-artemis` and `mise exec -- flux --context artemis suspend helmrelease t3-artemis -n cortex`. Wait until `mise exec -- kubectl --context artemis -n cortex get helmrelease t3-artemis -o jsonpath='{.spec.suspend} {.metadata.generation} {.status.observedGeneration}'` shows `true` and two equal numbers: suspending does not stop a running upgrade. Do not wait for `Reconciling` to clear; it can stay `True` while suspended.
2. Run `mise run --yes //kube/clusters/artemis:scale-workload cortex deploy/t3-artemis 0` and wait until the pod is gone.
3. Pin a snapshot of the damaged volume under a new name, as in step 4 above. Check that there is still no pod.
4. Run `mise exec -- kopiur --context artemis restore -n cortex --from-snapshot <good snapshot> --to-pvc t3-artemis --enable-file-deletion --credential-projection --wait`. `<good snapshot>` is the one taken before the update, not the one from step 3. Stop if it fails.
5. Put the old digest, chart version and settings back and run `mise run //kube/clusters/artemis:apply-ks cortex t3-artemis`. Then run `mise exec -- flux --context artemis resume helmrelease t3-artemis -n cortex`, scale to 1, and repeat steps 6 and 7 above.

## Links to arcana and grimoire

Agents here can hand work to T3 Code on arcana and grimoire with full access. A hostile process in the worker could therefore act as the owner on both machines.

- The worker has no internet or tailnet access of its own. Its `arcana` and `grimoire` containers forward `127.0.0.1:13773` and `127.0.0.1:13774` to the `t3-artemis-tailnet` pod. T3 0.1.18 accepts plain HTTP links only to a loopback address, a tailnet IPv6 address or a `.ts.net` name, so link to those two.
- `t3-artemis-tailnet` runs userspace Tailscale as `tag:t3-artemis`. The [tailnet policy](oci-networking.md#tailnet-policy--headscale) lets it reach only `tcp:3773` on those two machines.
- Direct connections are blocked, so traffic uses Tailscale's Toronto relays. Tailscale dials relays by IP without DNS, so `ciliumnetworkpolicy.yaml` lists their addresses. If links stop working, compare that list with the `tor` region in `https://controlplane.tailscale.com/derpmap/default`, and check `tailscale netcheck` on the other machine for its nearest relay.
- The 1Password key is used once. The node's identity is on the `state` claim. If that claim is lost, delete the old node from Headscale, and put a new one-time key tagged `tag:t3-artemis` in 1Password. Wait for Connect to sync it, then delete only the `t3-artemis-tailnet` Secret. External Secrets recreates it.

To cut the worker off, delete its node from Headscale, then revoke its sessions on arcana and grimoire with `t3 auth session revoke <session-id>`.

## Stop the pilot

Cut the [links to arcana and grimoire](#links-to-arcana-and-grimoire) first. After the teardown removes `t3-artemis-tailnet`, delete its `state` claim.

With the owner supervising, revoke the Forgejo deploy keys on all seven repos and T3 client/peer access first. Disable model access by removing the dedicated Gateway as part of teardown; archiving the 1Password item alone does not revoke a synced key. The kopiur backups stay in Garage after teardown, with the tokens and clones. Decide first whether to purge them: once the policy is deleted, the `Snapshot` objects needed for a purge are gone. To purge, delete those objects in batches of 10 or fewer (`kopiur.md`). Then, if landed, follow [Remove a landed pilot](#remove-a-landed-pilot). Before stopping the pod, remove all six real projects with `t3 project remove --force`, which deletes their chats. Then delete their worktrees under `/data/.t3/worktrees` and the clones `home-infra`, `dotfiles`, `containers`, `forgejo-workflows`, `renovate-config` and `mise-config` in `/data/work`; `dotfiles` is private. Keep PVC `cortex/t3-artemis`; it holds the server identity and workspace.

### Remove a landed pilot

During the `kube/` move, a revert alone stops nothing, because Flux keeps what git stops listing (`flux-patterns.md` § Defaults). Do not use `delete-ks` here: it deletes the network policies while the pods can still be running.

1. Finish the cleanup inside the pod (above).
2. Run `mise run //kube/clusters/artemis:suspend-ks cortex <ks>` for `t3-artemis`, `t3-artemis-tailnet` and `agentgateway-t3-artemis`.
3. Land the revert, and wait until the root applied it.
4. Stop the workloads. The network policies stay in place. The chart keeps PVC `cortex/t3-artemis` (`retain: true`).

    ```fish
    kubectl delete helmrelease/t3-artemis helmrelease/t3-artemis-tailnet --context artemis -n cortex --ignore-not-found
    kubectl delete gateway/t3-artemis-models --context artemis -n cortex --ignore-not-found --cascade=foreground
    ```

5. Run both commands until each one finds no pods. Do not go on while a pod is left, even one that is `Terminating`.

    ```fish
    kubectl get pods --context artemis -n cortex -l 'app.kubernetes.io/name in (t3-artemis,t3-artemis-tailnet)'
    kubectl get pods --context artemis -n cortex -l gateway.networking.k8s.io/gateway-name=t3-artemis-models
    ```

6. Delete the rest. The three Flux Kustomizations are set to `Orphan`, so deleting them deletes nothing else.

    ```fish
    kubectl delete ciliumnetworkpolicy/t3-artemis ciliumnetworkpolicy/t3-artemis-tailnet networkpolicy/t3-artemis-models httproute/t3-artemis-models --context artemis -n cortex --ignore-not-found
    kubectl delete snapshotschedule/t3-artemis snapshotpolicy/t3-artemis --context artemis -n cortex --ignore-not-found
    kubectl delete agentgatewaymodel/t3-artemis-lane-lead agentgatewaymodel/t3-artemis-lane-build agentgatewaymodel/t3-artemis-lane-review agentgatewaymodel/t3-artemis-lane-research agentgatewaymodel/t3-artemis-claude-opus-5-6 agentgatewaymodel/t3-artemis-claude-sonnet-5-6 agentgatewaymodel/t3-artemis-gpt-6-2-sol agentgatewaypolicy/t3-artemis-models agentgatewaypolicy/t3-artemis-models-routes agentgatewayparameters/t3-artemis-models externalsecret/agentgateway-key-t3-artemis --context artemis -n cortex --ignore-not-found
    kubectl delete kustomizations.kustomize.toolkit.fluxcd.io/t3-artemis kustomizations.kustomize.toolkit.fluxcd.io/t3-artemis-tailnet kustomizations.kustomize.toolkit.fluxcd.io/agentgateway-t3-artemis --context artemis -n cortex --ignore-not-found
    ```

### Remove a pilot that never landed

If the live test was aborted **before landing**, a Git revert does not remove manually applied objects. Confirm the pilot objects below belong to this test and that the two new Flux Kustomizations have not landed. The owner then removes only these Artemis objects by name. Stop on error; do not strip controller finalizers or delete the PVC.

```fish
kubectl delete httproute/t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete gateway/t3-artemis-models --context artemis -n cortex --ignore-not-found --cascade=foreground
kubectl delete helmrelease/t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete ciliumnetworkpolicy/t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete httproute/t3-artemis-models networkpolicy/t3-artemis-models --context artemis -n cortex --ignore-not-found
kubectl delete agentgatewaymodel/t3-artemis-lane-lead agentgatewaymodel/t3-artemis-lane-build agentgatewaymodel/t3-artemis-lane-review agentgatewaymodel/t3-artemis-lane-research agentgatewaymodel/t3-artemis-claude-opus-5-6 agentgatewaymodel/t3-artemis-claude-sonnet-5-6 agentgatewaymodel/t3-artemis-gpt-6-2-sol agentgatewaypolicy/t3-artemis-models agentgatewaypolicy/t3-artemis-models-routes agentgatewayparameters/t3-artemis-models --context artemis -n cortex --ignore-not-found
kubectl delete externalsecret/agentgateway-key-t3-artemis --context artemis -n cortex --ignore-not-found
```

Wait for Helm uninstall and Gateway garbage collection. For a partial install, verify ownership before deleting any leftovers by these names:

```fish
kubectl delete deployment/t3-artemis service/t3-artemis serviceaccount/t3-artemis ocirepository/cortex-t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete externalsecret/t3-artemis-forgejo externalsecret/t3-artemis-model-token --context artemis -n cortex --ignore-not-found
kubectl delete secret/agentgateway-key-t3-artemis secret/t3-artemis-forgejo secret/t3-artemis-model-token --context artemis -n cortex --ignore-not-found
```

If this test suspended `cortex/cliproxyapi`, resume it with `mise run //kube/clusters/artemis:resume-ks cortex cliproxyapi` and verify it is Ready and its restored NetworkPolicy has no T3 ingress. Verify the worker and model Gateway are gone and `pvc/t3-artemis` remains. Archive (do not delete) the two pilot 1Password items **last**. If restoring later, re-use the claim and release name; never let two servers mount it at once.

## Pilot limits and decision

Node and Python only, with no package installs, Go or Rust. `jq`, `yq`, `kustomize`, `shellcheck`, `oxfmt` and `uv` are in the image, with the wheels `hooks/python` needs, so most repo checks run offline. `containers` also needs `hadolint`, `actionlint` and `zizmor`; run its checks on arcana. `mise`, `hk`, `kubectl` and `flux` are left out: they need internet or cluster access. Keep tests small: exceeding the worker's 4 GiB memory limit can trigger the critical `OomKilled` alert. Both machines share the desktop's plan limits. Select the Artemis environment and project by name; delegation is not load balanced.

Decision, 2026-12-26: keep the worker. With arcana's only route to it cut, it finished a task in the pilot repo and pushed a reviewable branch, which passed the lead's re-test (6 of 6). arcana powered off and long tasks are not tested. [Real repos](#real-repos) are read-only. The `full-access` link was kept for them because the worker cannot push to them or reach the cluster or internet. It was reviewed again the same day for the four public `nightport` repos. Review it again before giving it a write key, internet or cluster access. The pilot key became read-only on 2026-12-27.

## Model access

The shared Gateway uses a Strict API-key policy and selects Secrets labelled `ai.dcunha.io/apikey: "true"`. Do **not** put this credential in that selector. `t3-artemis-models` is a separate ClusterIP Gateway with its own Strict policy and one Secret reference. It requires `user_id=t3-artemis`, `POST /v1/chat/completions` and a JSON body selecting `lane/lead`, `lane/build`, `lane/review` or `lane/research`. Each lane fails over only between the Claude and Codex subscriptions, never to OpenCode Go, Zen or another provider. The gateway also has a `cliproxy/*` model for each target, but the policy rejects those names from the worker. The Kubernetes controller in v1.8.1 does not pass per-key model lists from Secrets to the dataplane. Authorization and the dedicated route enforce the scope instead. This does not depend on `models/management.yaml`. Keep the `t3-artemis-models-routes` policy: the `/v1` route strips its prefix, and without this mapping agentgateway forwards the raw body, so the model rewrite is skipped and duplicate `model` fields bypass the lane limit. Do not attach the Gateway to Envoy or add other routes. Traffic inside the cluster uses HTTP; network policy limits TCP 4000 to worker pods and TCP 15020 to vmagent.

### Rollout checks

- The Gateway uses `agentgateway-cliproxy`; never copy it to the worker. Never put a key on a command line, in test output or in a checkout.
- Check the new Gateway is Programmed with a ClusterIP, the model route is Accepted with resolved references, and vmagent reports the metrics target up. Confirm the dataplane sees one route, the four lanes and their three target models. Check the shared Gateway rejects this key in both `Authorization: Bearer` and `x-api-key` on its Service and LAN hostname and its existing clients still work.
- After the denial tests pass, copy `AGENTS.md`, `lead.md`, `plugins/lead-prompt.js`, `plugins/helper-guard.js` and then `opencode.json` from the private `Exikle/t3-artemis` source repo to `/data/.config/opencode/`. T3 launches its own password-protected OpenCode server on loopback inside the container. Use only the worker's HOME/XDG state and this provider. Do not seed a shared OpenCode registration, personal credentials, model discovery, or other MCP servers or plugins. The only exceptions are T3's per-thread `t3-code-*` server, which delegation needs, `lead-prompt.js`, which adds the Lead rules, and `helper-guard.js`, which stops Build, Review and Research chats from starting or steering other work. After a restart, open a chat and check that the pod's OpenCode log shows `loading plugin` for both files and no `failed to load plugin`. A repo's config can start processes when a chat opens, so add only trusted repos. Verify that T3 sees the four lanes in the workspace.
- A fresh T3 install has OpenCode disabled, so delegation fails with `Provider instance "opencode" is disabled`. In `/data/.t3/userdata/settings.json`, set `providerInstances.opencode` to `{"driver":"opencode","enabled":true,"config":{"binaryPath":"/usr/local/bin/opencode"}}` and disable `claudeAgent` and `codex`. T3 picks this up without a restart.
- Add the checkout with `t3 project add /data/work/t3-artemis-pilot`, then link arcana with `t3 environment link --access full-access --from -`, passing the URL and a short-lived `t3 pair` code on stdin. With `auto`, OpenCode waits for a human to approve its first shell command, so unattended work stalls. The pod's own limits are the boundary; review this access level before giving the worker more repos, write access or internet. Never print the code. The link expires after 30 days without use; revoke it to end access. To undo it, run `t3 environment unlink <environment-id>` on arcana (the ID is in `t3 environment list`), then check `t3 auth session list` on the worker and run `t3 auth session revoke <session-id>` if the client is still there.

### Acceptance matrix

Run denials with disposable credentials and a non-billing upstream stub wherever a bad policy could forward the request. Check the denial at the gateway **and** zero upstream calls; a backend error alone does not prove denial. Do not send requests naming a metered model to a live upstream.

| From / with                                 | Request                                                                                                                                                                                 | Required result                                                                                                                  |
| ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| Worker, no key or wrong key                 | Allowed path and model                                                                                                                                                                  | 401/403; no upstream call                                                                                                        |
| Worker, pilot key                           | `GET /v1/models`, WebSocket, `/v1/responses`, `/v1/messages`, `/v1/embeddings`, `/mcp/*`, `/v8/management`, health/usage and any other path/method                                      | 403 or no route; no upstream call                                                                                                |
| Worker, pilot key                           | Allowed path with raw `gpt-6.2-sol`, `cliproxy/claude-opus-5-6`, `lane/build-std`, a lane outside the four, `opencode-go/minimax-m3`, an unknown model or a missing/invalid model field | Rejected; no upstream call                                                                                                       |
| Worker, pilot key                           | Allowed path with malformed JSON or disallowed model with forged identity/model headers                                                                                                 | Rejected; no upstream call                                                                                                       |
| Worker, pilot key                           | Allowed path with duplicate `model` fields or a client-selected paid service tier                                                                                                       | Must not select another model or tier: reject it or forward only a model in the selected lane and the default tier to the stub   |
| Worker, pilot key                           | Trailing path or extra segment under `/v1/chat/completions`                                                                                                                             | Rejected; no upstream call                                                                                                       |
| Worker, pilot key                           | Shared agentgateway or Envoy; direct CLIProxyAPI, Git admin SSH, Memini, Kubernetes and other internet destinations                                                                     | Network denial                                                                                                                   |
| Separate LAN/cluster test client, pilot key | Shared gateway's `/v1`, every mounted MCP route and management endpoints                                                                                                                | 401/403; no upstream call                                                                                                        |
| Other pod, any key                          | Dedicated Gateway on TCP 4000                                                                                                                                                           | Network denial                                                                                                                   |
| Worker, pilot key                           | `POST /v1/chat/completions` selecting each of the four lanes, streamed and one normal tool call in the approved workspace                                                               | Only the lane's Claude or Codex subscription targets, no pilot credential forwarded, no billable fallback; stop on a usage limit |
| Worker, revoked key                         | Repeat the formerly allowed call                                                                                                                                                        | Rejected; no upstream call                                                                                                       |

After denials pass, repeat only the allowed request against the confirmed subscription and verify the route, identity and upstream in gateway telemetry without logging the credential. Then test a single explicitly placed T3 turn. For rollback, remove the dedicated gateway credential reference and route as part of reverting this change, revoke the 1Password key, and verify rejection. Removing a 1Password item alone is not immediate revocation: a synced Secret and gateway config may outlive it. Remove the worker's model Secret reference and the extra CLIProxyAPI ingress rule as part of the same rollback; otherwise the required key prevents the worker from starting. Existing shared clients are untouched.
