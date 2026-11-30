# Landing a change by hand — home-infra

`commit-style.md` § The sequence is the default path (`test-ks`, the user's confirmation, then
`land`), and it wins. This file is the manual fallback. Use it when a task fails, or when `land`
stops halfway. The examples use Artemis. For Frostlink, use the same tasks under
`//kube/clusters/frostlink:` and `--context frostlink`.

## What `land` checks and does

`land` refuses to start unless the branch has commits that `main` does not have, the worktree is
clean, and the main checkout is on `main` and clean. If `origin/main` moved, it rebases the
branch. It stops with "main moved under your test, re-test" when the new commits touch
`kube/base/`, `kube/components/` or the path of a tested Kustomization. `--force` skips that
stop. It waits up to 15 minutes for the artifact of each cluster. If the OCIRepository goes
`Ready=False`, or the `Push OCI Artifact` run fails, it stops and leaves the Kustomizations
suspended. Otherwise it resumes the root first and each target after it, then removes the
worktree and the remote branch.

For each target that uses an `ExternalArtifact`, `land` waits for that artifact to carry the
commit before it resumes the target. If the wait times out after about 3 minutes, `land` leaves
the target suspended and exits with an error. If a step during resume fails, `land` prints the
pending resume commands in order, with the roots first. The same artifact check applies before
a manual resume.

## Step 0. Suspend the root and the target

Suspend both, in two calls. `apply-ks` does not suspend for you. Order does not matter, and both
calls are idempotent.

```bash
mise run //kube/clusters/artemis:suspend-ks flux-system flux-system
mise run //kube/clusters/artemis:suspend-ks <ns> <ks-name>
```

`apply-ks` writes your uncommitted edits. Children reconcile on their own interval, and a child
that reconciles during a session silently reverts those edits. Across a dependency chain, a stale
child can cascade into deleted CRs and PVCs. The data survives, but the objects do not. Nothing
errors if you forget.

## Step 1. Write the changes in a fresh worktree

`mise run //:wt:new` branches from the local `main`, and the local `main` falls behind as
Renovate merges land. An `apply-ks` from a stale tree silently reverts those bumps live. So pull
first. `<main>` is the main checkout, the parent of `.worktrees/`
(`dirname "$(git rev-parse --path-format=absolute --git-common-dir)"`):

```bash
git -C <main> pull --ff-only
mise run //:wt:new <type>/<slug>
```

## Step 2. Apply from the worktree

Run `mise run //kube/clusters/artemis:apply-ks <ns> <ks-name>` with the worktree as the working
directory, so that mise uses the task files of the worktree. From the main checkout, it builds
the manifests of `main` and silently re-applies the old version.

## Step 3. Wait for the user

Wait until the user tells you that it works. A running pod is not confirmation.

## Step 4. Commit and push through the main checkout

Commit in the worktree. Then land the commit on `main` through the main checkout. The
`agent-main-checkout` hk step blocks only agent commits there, not merges or pushes.

```bash
git -C <worktree> fetch origin
git -C <worktree> rebase origin/main          # only if main moved; re-test if it did
git -C <main> status --short --branch         # must be on main, clean
git -C <main> pull --ff-only
git -C <main> merge --ff-only <type>/<slug>
git -C <main> push origin main
```

After step 5, run `mise run //:wt:rm <type>/<slug>`.

## Step 5. Wait for the artifact, then resume

Wait for the `Push OCI Artifact` run on your commit to go green. It is one workflow with an
`Artemis` job and a `Frostlink` job. A cluster's job runs when its `apps/` or `components/`
changed, and both run when `kube/base/` or `kube/components/` changed. A skipped job did not
run. Then run `mise run //kube/clusters/artemis:sync-flux ocirepo flux-system` until the
artifact carries your commit:

```bash
kubectl get ocirepository -n flux-system flux-system --context artemis \
  -o jsonpath='{.status.artifact.metadata.org\.opencontainers\.image\.revision}'
# main@sha1:<git sha> — compare against `git rev-parse HEAD`
```

Use that metadata field, not `.status.artifact.revision`, which is `main@sha256:<OCI digest>`
and never matches a git sha. Do not watch for a change in the digest either: if an earlier sync
already pulled the artifact, it never changes again. Name `flux-system` in the sync. Without the
name, `sync-flux ocirepo` annotates every OCIRepository in the cluster. The artifact names are
`exikle/artemis` and `exikle/frostlink`.

An app Kustomization reads its own `ExternalArtifact` (`app-structure.md` § Per-app artifacts).
If the content of the app changed, wait until that artifact carries your commit too:
`kubectl get externalartifact -n <ns> <app-folder> --context artemis -o jsonpath='{.status.artifact.metadata.org\.opencontainers\.image\.revision}'`.

Then resume, root first and then the target, as two calls:

```bash
mise run //kube/clusters/artemis:resume-ks flux-system flux-system
mise run //kube/clusters/artemis:resume-ks <ns> <ks-name>
```

`resume-ks` refuses to wake a child while the root is still suspended, and it warns if anything
else is still suspended. A resume before the artifact is rebuilt applies the old revision and
silently reverts what you landed. `✔ applied revision` alone proves nothing. Make sure that the
live object still carries your field.
