# Artemis T3 Code pilot

Do not land the intermediate commits on their own. This is one worker, not a pool: T3 keeps SQLite, peer identity and the operator's checkout on a retained 20 GiB claim. `Recreate` avoids sharing the claim between T3 pods. kopiur backs the claim up every hour to Garage on atlas, the only backup copy. The backup holds everything on the claim: T3 access tokens, chat history and the clones in `/data/work`, including private `dotfiles`. `restore-pvc` keeps files that are newer than the snapshot, and a stale SQLite `-wal` or `-shm` file can damage the restored database. For an exact copy, stop the app and use `kopiur restore --enable-file-deletion`.

## Creation and rollout order

After owner approval, follow this order. Keep the HelmRelease unsuspended when landing. A missing item, invalid digest or suspended release can leave Flux NotReady and raise a critical alert.

1. Commit the review fixes. The main-gateway alert fix can land on its own; do not land the pilot in pieces.
2. Confirm the Codex login has no API key, paid credits or overage, and that extra usage is off on the Claude account. The gateway cannot enforce either. See [model access](#model-access). Stop if this cannot be confirmed.
3. Put `ssh_config`, `known_hosts`, `opencode.json`, `AGENTS.md`, `lead.md`, `plugins/lead.js`, `plugins/helper-guard.js`, `prove.sh` and a README in the private source repo `Exikle/t3-artemis`. The `Dockerfile` and `docker-bake.hcl` belong in `nightport/containers` under `apps/t3-artemis`, following the Dogear pattern. The source fetch is read-only. Do not bake credentials, the source checkout or other private code into the image or its layers.
4. Create the separate private work repo `Exikle/t3-artemis-pilot` with Actions off and direct pushes to `main` disabled. Keep it free of sensitive code, secrets and dependencies. Tests use only Node or Python built-ins. Confirm outsiders cannot list or clone either private repo.
5. Register a dedicated non-interactive write deploy key on `Exikle/t3-artemis-pilot` only. Never install it on `Exikle/t3-artemis`: that would let the worker change what goes into the image. Never add it to a user account, or with write access to any other repo. For read-only use, see [Real repos](#real-repos).
6. Prepare both Artemis 1Password items before Flux sees the pilot manifests:
    - `t3-artemis-models/API_KEY`: the dedicated model key for the isolated gateway.
    - `t3-artemis-forgejo/SSH_PRIVATE_KEY`: the deploy key's private half, including its final newline. The pod mounts it read-only, root-owned and group-readable by GID 1000; it is not an environment variable or a file on the PVC.
7. Build from the containers entry and run `prove.sh` from the private source checkout against the local image. Release `git.dcunha.io/nightport/t3-artemis:0.1.18` through `nightport/containers`. Verify a clean client can pull without credentials. Pin the published digest, not the local image ID. Only the image is public; the two repos and the T3 service stay private.

8. Rebase onto current `origin/main` before testing or landing.
9. In the supervised live test, reconcile `cortex/agentgateway-t3-artemis` first, then `cortex/cliproxyapi`, then `cortex/t3-artemis`. Verify ExternalSecrets, the deployment, the retained `miroir` claim, UID/GID 1000 and the absence of a Kubernetes token. Check the environment ID and checkout survive restart. Verify LAN TLS and WebSockets through `network/internal-gateway` only; a non-gateway pod must not connect to 3773. Verify the worker reaches only the named Git and model endpoints and the `t3-artemis-tailnet` pod, on their specified ports. Check admin SSH, Memini, Kubernetes, shared Envoy/agentgateway and internet egress are denied. Run the model and Git access checks before enabling real work, then land the pilot resources together. Pair from arcana in a private operator session only after an isolated turn works, using the narrowest peer access that permits the task. Remote worktrees start from that host's default branch; keep unpublished work local.

## Git access

HTTPS Git URLs for `git.dcunha.io` are rewritten to SSH. SSH resolves `forgejo-ssh.external-endpoints.svc.cluster.local`, a selectorless headless Service with an external EndpointSlice. Cilium treats `toServices` for a selectorless Service as CIDRs derived from its EndpointSlices. Use a fixed `10.10.99.24/32` on TCP 22 so changing the endpoint or its DNS does not expand access. The worker also allows the exact DNS query to CoreDNS. Git does not go through edge. Hestia serves Git-only public-key SSH as `git` on that address; admin SSH is on `10.10.99.204:22`. See [Hestia's Forgejo notes](hestia.md#forgejo).

The Ed25519 pin comes from Hestia's committed [Comin SSH pin](../../nix/hosts/hestia/configuration.nix), also present in arcana's existing trust for both names. Strict checking fails closed if the host key changes. Commits default to `T3 Artemis Pilot Bot`, not the owner's identity.

Use a dedicated private pilot repo with Actions disabled, direct pushes to `main` disabled, no sensitive code or repo secrets, and no dependencies. Check Forgejo's repo settings show Actions off before using the key, and confirm a disposable branch push starts no workflow run. A branch push can otherwise run a workflow with repo and owner secrets. Branch protection also does not prevent a write deploy key from changing repo visibility via a push option. Verify the repo stays private after test pushes. Do not store sensitive content in it.

Before approving tasks, verify clone, tests and a disposable branch push, and that the key cannot read any private repo except the pilot and `dotfiles`. Prove Forgejo rejects a real fast-forward push of a benign new commit using only this key against the disposable pilot's protected `main`. Check its tip is unchanged. A no-op or `--dry-run` push does not prove branch protection. Never run this test against production `main`.

## Real repos

`Exikle/home-infra`, `Exikle/dotfiles`, `nightport/containers`, `nightport/forgejo-workflows`, `nightport/renovate-config` and `nightport/mise-config` are cloned in `/data/work` and added as T3 projects. All six use the pilot's key, registered on each repo as the read-only deploy key `t3-artemis read-only`. Forgejo refuses a push to any of them. When adding a key through the API, send `read_only: true` and read it back before cloning: a missing value means write access.

To remove one repo, save any unlanded diffs, then run `t3 project remove --force <project>`, which deletes its chats. Delete its worktrees under `/data/.t3/worktrees`, its clone and its deploy key, in that order.

Keep these keys read-only. A pushed branch can bring its own workflow, and Actions can read the signing, registry and package secrets. A write key can also make a private repo public through a push option.

The worker cannot push finished work. In its worktree, run `git add -N .`, then `git diff --binary <base>`, where `<base>` is the commit it started from. This includes new files and commits. Apply the patch in a worktree on arcana, then review, test and land it there. Tested on 2026-12-26 with one uncommitted docs edit: the file matched on both machines.

## Links to arcana and grimoire

Agents here can hand work to T3 Code on arcana and grimoire with full access. A hostile process in the worker could therefore act as the owner on both machines.

- The worker has no internet or tailnet access of its own. Its `arcana` and `grimoire` containers forward `127.0.0.1:13773` and `127.0.0.1:13774` to the `t3-artemis-tailnet` pod. T3 0.1.18 accepts plain HTTP links only to a loopback address, a tailnet IPv6 address or a `.ts.net` name, so link to those two.
- `t3-artemis-tailnet` runs userspace Tailscale as `tag:t3-artemis`. The [tailnet policy](oci-networking.md#tailnet-policy--headscale) lets it reach only `tcp:3773` on those two machines.
- Direct connections are blocked, so traffic uses Tailscale's Toronto relays. Tailscale dials relays by IP without DNS, so `ciliumnetworkpolicy.yaml` lists their addresses. If links stop working, compare that list with the `tor` region in `https://controlplane.tailscale.com/derpmap/default`, and check `tailscale netcheck` on the other machine for its nearest relay.
- The 1Password key is used once. The node's identity is on the `state` claim. If that claim is lost, delete the old node from Headscale, and put a new one-time key tagged `tag:t3-artemis` in 1Password. Wait for Connect to sync it, then delete only the `t3-artemis-tailnet` Secret. External Secrets recreates it.

To cut the worker off, delete its node from Headscale, then revoke its sessions on arcana and grimoire with `t3 auth session revoke <session-id>`.

## Stop the pilot

Cut the [links to arcana and grimoire](#links-to-arcana-and-grimoire) first. After Flux prunes `t3-artemis-tailnet`, delete its `state` claim.

With the owner supervising, revoke the Forgejo deploy keys on all seven repos and T3 client/peer access first. Disable model access by removing the dedicated Gateway as part of teardown; archiving the 1Password item alone does not revoke a synced key. The kopiur backups stay in Garage after teardown, with the tokens and clones. Decide first whether to purge them: once Flux prunes the policy, the `Snapshot` objects needed for a purge are gone. To purge, delete those objects in batches of 10 or fewer (`kopiur.md`). Then, if landed, revert the pilot manifests and let Flux prune them. Before stopping the pod, remove all six real projects with `t3 project remove --force`, which deletes their chats. Then delete their worktrees under `/data/.t3/worktrees` and the clones `home-infra`, `dotfiles`, `containers`, `forgejo-workflows`, `renovate-config` and `mise-config` in `/data/work`; `dotfiles` is private. Keep PVC `cortex/t3-artemis`; it holds the server identity and workspace.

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

Decision, 2026-12-26: keep the worker. With arcana's only route to it cut, it finished a task in the pilot repo and pushed a reviewable branch, which passed the lead's re-test (6 of 6). arcana powered off and long tasks are not tested. [Real repos](#real-repos) are read-only. The `full-access` link was kept for them because the worker cannot push to them or reach the cluster or internet. It was reviewed again the same day for the four public `nightport` repos. Review it again before giving it a write key, internet or cluster access.

## Model access

The shared Gateway uses a Strict API-key policy and selects Secrets labelled `ai.dcunha.io/apikey: "true"`. Do **not** put this credential in that selector. `t3-artemis-models` is a separate ClusterIP Gateway with its own Strict policy and one Secret reference. It requires `user_id=t3-artemis`, `POST /v1/chat/completions` and a JSON body selecting `lane/lead`, `lane/build`, `lane/review` or `lane/research`. Each lane fails over only between the Claude and Codex subscriptions, never to OpenCode Go, Zen or another provider. The gateway also has a `cliproxy/*` model for each target, but the policy rejects those names from the worker. The Kubernetes controller in v1.8.1 does not pass per-key model lists from Secrets to the dataplane. Authorization and the dedicated route enforce the scope instead. This does not depend on `models/management.yaml`. Keep the `t3-artemis-models-routes` policy: the `/v1` route strips its prefix, and without this mapping agentgateway forwards the raw body, so the model rewrite is skipped and duplicate `model` fields bypass the lane limit. Do not attach the Gateway to Envoy or add other routes. Traffic inside the cluster uses HTTP; network policy limits TCP 4000 to worker pods and TCP 15020 to vmagent.

### Rollout checks

- The Gateway uses `agentgateway-cliproxy`; never copy it to the worker. Never put a key on a command line, in test output or in a checkout.
- Check the new Gateway is Programmed with a ClusterIP, the model route is Accepted with resolved references, and vmagent reports the metrics target up. Confirm the dataplane sees one route, the four lanes and their three target models. Check the shared Gateway rejects this key in both `Authorization: Bearer` and `x-api-key` on its Service and LAN hostname and its existing clients still work.
- After the denial tests pass, copy `AGENTS.md`, `lead.md`, `plugins/lead.js`, `plugins/helper-guard.js` and then `opencode.json` from the private `Exikle/t3-artemis` source repo to `/data/.config/opencode/`. T3 launches its own password-protected OpenCode server on loopback inside the container. Use only the worker's HOME/XDG state and this provider. Do not seed a shared OpenCode registration, personal credentials, model discovery, or other MCP servers or plugins. The only exceptions are T3's per-thread `t3-code-*` server, which delegation needs, `lead.js`, which adds the Lead rules, and `helper-guard.js`, which stops Build, Review and Research chats from starting or steering other work. After a restart, open a chat and check that the pod's OpenCode log shows `loading plugin` for both files. A repo's config can start processes when a chat opens, so add only trusted repos. Verify that T3 sees the four lanes in the workspace.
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
