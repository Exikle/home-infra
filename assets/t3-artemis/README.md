# Artemis T3 Code pilot

Draft only: the image digest is a placeholder. Do not land this branch as-is or land the intermediate commits on their own. This is one worker, not a pool: T3 keeps SQLite, peer identity and the operator's checkout on a retained 20 GiB claim. `Recreate` avoids sharing the claim between T3 pods. The claim is not a backup.

## Creation and rollout order

After owner approval, follow this order. Keep the HelmRelease unsuspended when landing. A missing item, invalid digest or suspended release can leave Flux NotReady and raise a critical alert.

1. Commit the review fixes. The main-gateway alert fix can land on its own; do not land the pilot in pieces.
2. Confirm the Codex login has no API key, paid credits or overage. See [model access](model-access.md). Stop if this cannot be confirmed.
3. Create the **private** Forgejo organization `t3-pilot` to own both the pilot repo and `git.dcunha.io/t3-pilot/t3-artemis`. Keep membership limited to the operator and a dedicated non-admin registry reader. No other packages or repos go here. Forgejo package visibility follows the owner. Do not use the public `nightport` organization or its shared release workflow: that workflow can also publish to a federated registry.
4. In `t3-pilot`, create the dedicated private pilot repo with Actions off and direct pushes to `main` disabled. Keep it free of sensitive code, secrets and dependencies. Tests may use only Node or Python built-ins. Do not add outside collaborators. The private organization is the outer boundary even if a push option changes the repo's visibility flag.
5. Register the public half of a dedicated non-interactive write deploy key on that repo only. Never add it to a user account, `home-infra`, `dotfiles`, `alcove`, `audire`, `keystone` or any other repo.
6. Prepare the Artemis 1Password items before Flux sees the pilot manifests:
    - `t3-artemis-registry/DOCKER_CONFIG_JSON`: use a dedicated restricted, non-admin account in a custom read-only team with Packages Read only, no repo assignments, no repo creation rights and no other memberships. Use a token scoped to `read:package`, not limited to public resources. It is not a per-package token; keeping this organization's only package the pilot image limits private access. Do not mount it inside the container or reuse the builder's login.
    - `t3-artemis-models/API_KEY`: the dedicated model key for the isolated gateway.
    - `t3-artemis-forgejo/SSH_PRIVATE_KEY`: the deploy key's private half, including its final newline. The pod mounts it read-only, root-owned and group-readable by GID 1000; it is not an environment variable or a file on the PVC.
7. Use the operator's authenticated builder with write access to the private org's packages. Build, run `prove.sh`, then push and pin the **push digest**, not the local image ID:

    ```fish
    podman --remote=false build --platform linux/amd64 -t localhost/t3-artemis:0.1.18 -f assets/t3-artemis/Containerfile assets/t3-artemis
    bash assets/t3-artemis/prove.sh localhost/t3-artemis:0.1.18
    set digest_file (mktemp)
    podman --remote=false push --digestfile "$digest_file" localhost/t3-artemis:0.1.18 docker://git.dcunha.io/t3-pilot/t3-artemis:0.1.18
    cat "$digest_file"
    ```

    An anonymous pull **must fail**. From clean clients, check anonymous and authenticated non-members cannot list the package or pull the digest. Check the pull-only login can pull but cannot push packages or clone the pilot repo. Check non-members cannot list or clone the repo. Stop on any unexpected access; never make the image public.

8. Rebase onto current `origin/main` before testing or landing.
9. In the supervised live test, reconcile `cortex/agentgateway-t3-artemis` first, then `cortex/cliproxyapi`, then `cortex/t3-artemis`. Verify ExternalSecrets, the deployment, the retained `miroir` claim, UID/GID 1000 and the absence of a Kubernetes token. Check the environment ID and checkout survive restart. Verify LAN TLS and WebSockets through `network/internal-gateway` only; a non-gateway pod must not connect to 3773. Verify the worker reaches only the named Git and model endpoints on their specified ports. Check admin SSH, Memini, Kubernetes, shared Envoy/agentgateway and internet egress are denied. Run the model and Git access checks before enabling real work, then land the pilot resources together. Pair from arcana in a private operator session only after an isolated turn works, using the narrowest peer access that permits the task. Remote worktrees start from that host's default branch; keep unpublished work local.

## Git access

HTTPS Git URLs for `git.dcunha.io` are rewritten to SSH. SSH resolves `forgejo-ssh.external-endpoints.svc.cluster.local`, a selectorless headless Service with an external EndpointSlice. Cilium treats `toServices` for a selectorless Service as CIDRs derived from its EndpointSlices. Use a fixed `10.10.99.24/32` on TCP 22 so changing the endpoint or its DNS does not expand access. The worker also allows the exact DNS query to CoreDNS. Git does not go through edge. Hestia serves Git-only public-key SSH as `git` on that address; admin SSH is on `10.10.99.204:22`. See [Hestia's Forgejo notes](../../.agents/references/hestia.md#forgejo).

The Ed25519 pin comes from Hestia's committed [Comin SSH pin](../../nix/hosts/hestia/configuration.nix), also present in arcana's existing trust for both names. Strict checking fails closed if the host key changes. Commits default to `T3 Artemis Pilot Bot`, not the owner's identity.

Use a dedicated private pilot repo with Actions disabled, direct pushes to `main` disabled, no sensitive code or repo secrets, and no dependencies. Check Forgejo's repo settings show Actions off before using the key, and confirm a disposable branch push starts no workflow run. A branch push can otherwise run a workflow with repo and owner secrets. Branch protection also does not prevent a write deploy key from changing repo visibility via a push option. Verify the repo stays private after test pushes. Do not store sensitive content in it.

Before approving tasks, verify clone, tests and a disposable branch push, and that the key cannot read another private repo. Prove Forgejo rejects a real fast-forward push of a benign new commit using only this key against the disposable pilot's protected `main`. Check its tip is unchanged. A no-op or `--dry-run` push does not prove branch protection. Never run this test against production `main`.

## Stop the pilot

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
kubectl delete deployment/t3-artemis service/t3-artemis serviceaccount/t3-artemis ocirepository/cortex-t3-artemis --context artemis -n cortex --ignore-not-found
kubectl delete externalsecret/t3-artemis-forgejo externalsecret/t3-artemis-model-token externalsecret/t3-artemis-registry --context artemis -n cortex --ignore-not-found
kubectl delete secret/agentgateway-key-t3-artemis secret/t3-artemis-forgejo secret/t3-artemis-model-token secret/t3-artemis-registry --context artemis -n cortex --ignore-not-found
```

If this test suspended `cortex/cliproxyapi`, resume it with `mise run //kube/clusters/artemis:resume-ks cortex cliproxyapi` and verify it is Ready and its restored NetworkPolicy has no T3 ingress. Verify the worker and model Gateway are gone and `pvc/t3-artemis` remains. Archive (do not delete) the three pilot 1Password items **last**. If restoring later, re-use the claim and release name; never let two servers mount it at once.

## Pilot limits and decision

Node and Python only, with no package installs, Go or Rust. Keep tests small: exceeding the worker's 4 GiB memory limit can trigger the critical `OomKilled` alert. Both machines share the desktop's plan limits. Select the Artemis environment and project by name; delegation is not load balanced. Keep the worker only if an explicitly placed task clones the pilot repo, makes a useful change, passes its tests and pushes a reviewable branch while arcana is offline, with the access checks still passing. Otherwise remove it using the steps above.
