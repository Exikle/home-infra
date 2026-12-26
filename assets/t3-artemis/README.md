# Artemis T3 Code pilot

Draft only: the image digest is a placeholder. Do not land this branch as-is or land the intermediate commits on their own. This is one worker, not a pool: T3 keeps SQLite, peer identity and the operator's checkout on a retained 20 GiB claim. `Recreate` avoids sharing the claim between T3 pods. The claim is not a backup.

## Private image

`nightport/containers` is the usual home for these images. Its release workflow can copy a release to the federated OCI registry, and its sandbox publish uses a mutable tag. The pilot needs neither. The Containerfile uses the tested Debian/Node base rather than that repo's usual Alpine or Ubuntu base. If this becomes permanent, move the build recipe and a `docker-bake.hcl` into `apps/t3-artemis/` there, but keep publishing private. Do not run the shared release workflow for the pilot.

After approval, use a private package under `git.dcunha.io/nightport` and verify an anonymous pull fails. Authenticate the builder through the operator's credential store, with write access only to that package. From the home-infra root:

```fish
podman --remote=false build --platform linux/amd64 -t localhost/t3-artemis:0.1.18 -f assets/t3-artemis/Containerfile assets/t3-artemis
bash assets/t3-artemis/prove.sh localhost/t3-artemis:0.1.18
set digest_file (mktemp)
podman --remote=false push --digestfile "$digest_file" localhost/t3-artemis:0.1.18 docker://git.dcunha.io/nightport/t3-artemis:0.1.18
cat "$digest_file"
```

Use the **push digest**, not the local image ID. Verify the pull-only registry login works and confirm an anonymous pull fails.

## Before landing

Prepare these items in the Artemis 1Password vault before Flux sees any of the pilot manifests:

- `t3-artemis-registry/DOCKER_CONFIG_JSON`: pull-only access to the private package. Do not mount it inside the container or reuse the builder's login.
- `t3-artemis-models/API_KEY`: the dedicated model key, after checking the [subscription and access requirements](model-access.md).
- `t3-artemis-forgejo/SSH_PRIVATE_KEY`: a dedicated non-interactive write deploy key. Register its public half only on the dedicated private pilot repo. Never add it to a user account, `home-infra`, `dotfiles`, `alcove`, `audire`, `keystone` or any other repo. The pod mounts it read-only, root-owned and group-readable by GID 1000; it is not an environment variable or a file on the PVC.

Pin the pushed digest and land the worker and model gateway together, with the HelmRelease unsuspended. A missing item, invalid digest or suspended release can leave Flux NotReady and raise a critical alert. Keep OpenCode and pairing disabled for real work until the live access checks pass.

## Git access

HTTPS Git URLs for `git.dcunha.io` are rewritten to SSH. SSH resolves `forgejo-ssh.external-endpoints.svc.cluster.local`, a selectorless headless Service with an external EndpointSlice. Cilium treats `toServices` for a selectorless Service as CIDRs derived from its EndpointSlices. Use a fixed `10.10.99.24/32` on TCP 22 so changing the endpoint or its DNS does not expand access. The worker also allows the exact DNS query to CoreDNS. Git does not go through edge. Hestia serves Git-only public-key SSH as `git` on that address; admin SSH is on `10.10.99.204:22`. See [Hestia's Forgejo notes](../../.agents/references/hestia.md#forgejo).

The Ed25519 pin comes from Hestia's committed [Comin SSH pin](../../nix/hosts/hestia/configuration.nix), also present in arcana's existing trust for both names. Strict checking fails closed if the host key changes. Commits default to `T3 Artemis Pilot Bot`, not the owner's identity.

Use a dedicated private pilot repo with Actions disabled, direct pushes to `main` disabled, no sensitive code or repo secrets, and no dependencies. Check Forgejo's repo settings show Actions off before using the key, and confirm a disposable branch push starts no workflow run. A branch push can otherwise run a workflow with repo and owner secrets. Branch protection also does not prevent a write deploy key from changing repo visibility via a push option. Verify the repo stays private after test pushes. Do not store sensitive content in it.

Before approving tasks, verify clone, tests and a disposable branch push, and that the key cannot read another private repo. Prove Forgejo rejects a real fast-forward push of a benign new commit using only this key against the disposable pilot's protected `main`. Check its tip is unchanged. A no-op or `--dry-run` push does not prove branch protection. Never run this test against production `main`.

## Rollout and rollback

1. Under an approved live test and landing flow, reconcile the model gateway and its CLIProxyAPI policy, then the worker. Verify all ExternalSecrets, the deployment, the retained `miroir` claim, UID/GID 1000 and the absence of a Kubernetes token. Check the environment ID and checkout survive restart. Verify LAN TLS and WebSockets through `network/internal-gateway` only; a non-gateway pod must not connect to 3773. Verify the worker can reach only the named Git and model endpoints over their specified ports. Check admin SSH, Memini, Kubernetes, shared Envoy/agentgateway and other internet egress are denied.
2. Run the [model access checks](model-access.md) and the Git checks above before enabling real work. Link from arcana only after an isolated OpenCode turn works. Use a private operator session for pairing and the narrowest peer access that permits the task. Select the Artemis environment and a matching project explicitly. Remote worktrees start from that host's default branch; keep unpublished work local.

### Stop the pilot

With the owner supervising, revoke the Forgejo deploy key and T3 client/peer access first. Disable model access by removing the dedicated Gateway as part of teardown; archiving the 1Password item alone does not revoke a synced key. If landed, revert the pilot manifests and let Flux prune them. Keep PVC `cortex/t3-artemis`; it holds the server identity and workspace.

If the live test was aborted **before landing**, a Git revert does not remove manually applied objects. Confirm the pilot objects below belong to this test and that the two new Flux Kustomizations have not landed. The owner then removes only these Artemis objects by name. Stop on error; do not strip controller finalizers or delete the PVC.

```fish
kubectl delete httproute/t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete gateway/t3-artemis-models --context artemis -n cortex --ignore-not-found --cascade=foreground
kubectl delete helmrelease/t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete ciliumnetworkpolicy/t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete httproute/t3-artemis-models networkpolicy/t3-artemis-models --context artemis -n cortex --ignore-not-found
kubectl delete agentgatewaymodel/t3-artemis-lane-build agentgatewaypolicy/t3-artemis-models agentgatewayparameters/t3-artemis-models --context artemis -n cortex --ignore-not-found
kubectl delete externalsecret/agentgateway-key-t3-artemis --context artemis -n cortex --ignore-not-found
```

Wait for Helm uninstall and Gateway garbage collection. For a partial install, verify ownership before deleting any leftovers by these names:

```fish
kubectl delete deployment/t3-artemis service/t3-artemis serviceaccount/t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete externalsecret/t3-artemis-forgejo externalsecret/t3-artemis-model-token externalsecret/t3-artemis-registry --context artemis -n cortex --ignore-not-found
kubectl delete secret/agentgateway-key-t3-artemis secret/t3-artemis-forgejo secret/t3-artemis-model-token secret/t3-artemis-registry --context artemis -n cortex --ignore-not-found
```

If this test suspended `cortex/cliproxyapi`, resume it with `mise run //kube/clusters/artemis:resume-ks cortex cliproxyapi` and verify it is Ready and its restored NetworkPolicy has no T3 ingress. Verify the worker and model Gateway are gone and `pvc/t3-artemis` remains. Archive (do not delete) the three pilot 1Password items **last**. If restoring later, re-use the claim and release name; never let two servers mount it at once.

## Pilot limits and decision

Node and Python only, with no package installs, Go or Rust. Both machines share the desktop's plan limits. Select the Artemis environment and project by name; delegation is not load balanced. Keep the worker only if an explicitly placed task clones the pilot repo, makes a useful change, passes its tests and pushes a reviewable branch while arcana is offline, with the access checks still passing. Otherwise remove it using the steps above.
