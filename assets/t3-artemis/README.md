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
- `t3-artemis-forgejo/SSH_PRIVATE_KEY`: a dedicated non-interactive write deploy key. Register its public half only on one approved Forgejo repo. Do not add it to a user account or any other repo. The pod mounts it read-only, root-owned and group-readable by GID 1000; it is not an environment variable or a file on the PVC.

Pin the pushed digest and land the worker and model gateway together, with the HelmRelease unsuspended. A missing item, invalid digest or suspended release can leave Flux NotReady and raise a critical alert. Keep OpenCode and pairing disabled for real work until the live access checks pass.

## Git access

HTTPS Git URLs for `git.dcunha.io` are rewritten to SSH. SSH resolves `forgejo-ssh.external-endpoints.svc.cluster.local`, a selectorless headless Service with an external EndpointSlice. Cilium treats `toServices` for a selectorless Service as CIDRs derived from its EndpointSlices. Use a fixed `10.10.99.24/32` on TCP 22 so changing the endpoint or its DNS does not expand access. The worker also allows the exact DNS query to CoreDNS. Git does not go through edge. Hestia serves Git-only public-key SSH as `git` on that address; admin SSH is on `10.10.99.204:22`. See [Hestia's Forgejo notes](../../.agents/references/hestia.md#forgejo).

The Ed25519 pin comes from Hestia's committed [Comin SSH pin](../../nix/hosts/hestia/configuration.nix), also present in arcana's existing trust for both names. Strict checking fails closed if the host key changes. Before approving tasks, confirm the selected repo can clone, run its tests and push a disposable branch, and that the key can't read a different private repo. Protect `main` with direct pushes disabled or with a push allowlist that excludes deploy keys. Prove the server rejects a real fast-forward push of a benign new commit using only this key on a disposable private repo with the same protection and deploy-key settings. Check the protected tip is unchanged. A no-op or `--dry-run` push doesn't prove branch protection. Don't use the pilot or production `main` as the test target. Review push-triggered workflows on the approved repo too; branch write access can trigger CI.

## Rollout and rollback

1. Under an approved live test and landing flow, reconcile the model gateway and its CLIProxyAPI policy, then the worker. Verify all ExternalSecrets, the deployment, the retained `miroir` claim, UID/GID 1000 and the absence of a Kubernetes token. Check the environment ID and checkout survive restart. Verify LAN TLS and WebSockets through `network/internal-gateway` only; a non-gateway pod must not connect to 3773. Verify the worker can reach only the named Git and model endpoints over their specified ports (and the package registry only if explicitly added). Check admin SSH, Memini, Kubernetes, shared Envoy/agentgateway and other internet egress are denied.
2. Run the [model access checks](model-access.md) and the Git checks above before enabling real work. Link from arcana only after an isolated OpenCode turn works. Use a private operator session for pairing and the narrowest peer access that permits the task. Select the Artemis environment and a matching project explicitly. Remote worktrees start from that host's default branch; keep unpublished work local.

For rollback, revoke the Forgejo deploy key, model key and T3 client/peer access first. Then revert the pilot resources while retaining the PVC. Take a protected backup before removing the claim. Treat that volume as sensitive because it holds the server identity and workspace. Re-use the claim and the original name if restoring this pilot; don't let two servers mount it at once.

A second host can keep explicitly placed jobs running when arcana is offline. It won't balance delegated tasks or add model quota. Run it for an always-on worker, not as a capacity fix.
