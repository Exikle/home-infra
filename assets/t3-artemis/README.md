# Artemis T3 Code pilot

The HelmRelease is suspended and its image digest is a placeholder. Don't land this as a running service until the private image has a real digest. This is one worker, not a pool: T3 keeps SQLite, peer identity and the operator's checkout on a retained 20 GiB claim. `Recreate` avoids sharing the claim between T3 pods. The claim is not a backup.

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

Use the **push digest**, not the image ID from the local build. In the Artemis 1Password vault prepare `t3-artemis-registry`, field `DOCKER_CONFIG_JSON`, with a pull-only credential for that package. Do not mount the credential into the container or reuse the builder's login.

## Rollout and rollback

1. Confirm a pull-only login works, pin the pushed digest and remove `spec.suspend`. Use the repo's approved live test and landing flow for `cortex/t3-artemis`. Check the ExternalSecret, claim, deployment and Ready pod. Verify the claim selects replicated `miroir`, pod UID/GID is 1000, no service account token is mounted, and the environment ID and a test Git checkout survive a restart. Confirm only `network/internal-gateway` accepts `t3-artemis.dcunha.io`; check LAN TLS and a WebSocket session, and verify no edge/public route. Verify a non-gateway pod cannot connect to 3773. From the worker verify no access to the public internet, cluster API, Forgejo, Memini, shared Envoy or shared agentgateway. DNS should resolve only the dedicated model gateway service. Use operator-seeded code, not a copied home, credential helper or checkout containing secrets.
2. Roll out the separate model gateway only after the server is healthy. Follow its access checks before mounting a key. OpenCode and pairing stay disabled for real work until those checks pass.
3. Link from arcana only after an isolated OpenCode turn works, using a private operator session for one-time pairing and the narrowest peer access that permits the task. Do not collect or log pairing output. Direct the lead to select the Artemis environment and a matching project explicitly. Remote worktrees start from that host's default branch; keep unpublished work local.

For rollback, revoke the model key and T3 client/peer access first, then revert the later gateway change and remove the worker route or revert the worker commit. Reverting the deployment does not remove the retained PVC; take a protected backup before any claim removal. Treat that volume as sensitive because it includes the server identity and workspace. Re-use the claim and the original name if restoring this pilot; don't let two servers mount it at once.

A second host can keep explicitly placed jobs running when arcana is offline. It won't balance delegated tasks or add model quota. Run it for an always-on worker, not as a capacity fix.
