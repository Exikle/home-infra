# Landing a change by hand — home-infra

`commit-style.md` § The sequence is the default path, and it wins. This file is the manual fallback.
Use it when a task fails, or when `land` stops halfway. Step 4 is for direct pushes only, never for a
PR. The examples use Artemis. For Frostlink, use the same tasks under `//kube/clusters/frostlink:` and
`--context frostlink`.

## What `land` checks and does

`land` refuses to start unless the branch has commits that `main` does not have, the worktree is
clean, and the main checkout is on `main` and clean. If `origin/main` moved, it rebases the branch.
It stops with "main moved under your test, re-test" when the new commits touch:

- the `ks.yaml`, path or namespace `kustomization.yaml` of a tested Kustomization, or the `base/` of
  its app
- `flux/`, `apps/kustomization.yaml` or `apps/flux-system/base/` of a target's cluster
- `kube/components/`, or the `ks.yaml` or `base/` of `kube/apps/flux-system/flux-instance/`, which patches every Kustomization
- a file directly in `kube/apps/` or `kube/base/`, or in their folder for `flux-system` or for the
  namespace of a target
- a file under `kube/` that your branch deleted or moved
- anything in `kube/base/`, `kube/clusters/<cluster>/apps/` or `kube/apps/` when a target is the root
  or `base`, except the app folders of the other cluster

A change to another app, to the other cluster's folder of the same app, or to the list of another
namespace, does not stop it. `--force`
skips that stop. `land` also stops before the push when the root or `base` is suspended and is not
one of the targets, because another session owns that pause. It waits up to 15 minutes for the
artifact of each cluster. If the OCIRepository goes `Ready=False`, or the `Push OCI Artifact` run
fails, it stops and leaves the Kustomizations suspended. Otherwise it waits until the root and then
`base` applied the current artifact. It resumes either one only if it is a target. Then it resumes
each target, and removes the worktree and the remote branch. A later commit on `main` that contains
yours also counts.

With `--pr <number>`, `land` does not rebase or push. It stops when the PR is not open, is a draft,
comes from a fork, has a hold note (⛔), or has another head than your local branch. It also stops
when a target is not suspended, when the title is not a conventional commit subject, when `hk check`
or `gitleaks` fails on the PR, or when a required check is not green. `gitleaks` uses the config and
ignore file of the main checkout and disregards `gitleaks:allow` comments, so a PR cannot loosen its
own scan. The commit hooks also fix `$schema` lines and refuse large files. `hk check` cannot do that,
so never skip the hooks. The "main moved" stop still applies. Then it squash-merges that exact commit, makes sure that the merge commit
is on `main`, and waits and resumes as above.

Forgejo cannot pin `main` for a merge, so a push can still land between the last check and the merge.
`land` looks for that right after the merge. If the push touched what you tested, it stops and leaves
the targets suspended. A new app cannot be suspended before it is on `main`, so Flux can already run
it with that push. `land` warns about each new target before the merge. If it then stops, check the
new app at once. If the merge worked but a later step fails, do not run `land` again: follow
§ Finish a merged PR by hand.

A push that lands after yours does not stop `land`, with or without `--pr`. Whoever pushed it tests
it on top of your commit.

For each target that uses an `ExternalArtifact`, `land` waits for that artifact to carry the
commit before it resumes the target. If the wait times out after about 3 minutes, `land` leaves
the target suspended and exits with an error. If a step during resume fails, `land` prints the
pending resume commands in order, with the root and `base` first. The same artifact check applies before
a manual resume.

## Step 0. Suspend the target

Suspend each Kustomization that you test. `apply-ks` does not suspend for you. The call is
idempotent. The root and `base` keep running. They do not set `spec.suspend`, so they do not
undo it.

```bash
mise run //kube/clusters/artemis:suspend-ks <ns> <ks-name>
```

This also covers an edit to the `ks.yaml` of the app. `apply-ks` renders with your local `ks.yaml`,
but it does not change the live Kustomization object, so its owner has nothing to revert.

`apply-ks` writes your uncommitted edits. Children reconcile on their own interval, and a child
that reconciles during a session silently reverts those edits. Across a dependency chain, a stale
child can cascade into deleted CRs and PVCs. The data survives, but the objects do not. Nothing
errors if you forget.

## Step 1. Write the changes in a fresh worktree

Start a T3 worktree thread from `origin/main`, not the local `main`. The local `main` falls behind
as Renovate merges land, and an `apply-ks` from a stale tree silently reverts those bumps live.
T3 runs `mise run //:wt:setup` to copy in the `.worktreeinclude` files. If they are missing, run
it from the worktree.

## Step 2. Apply from the worktree

Run `mise run //kube/clusters/artemis:apply-ks <ns> <ks-name>` with the worktree as the working
directory, so that mise uses the task files of the worktree. From the main checkout, it builds
the manifests of `main` and silently re-applies the old version.

## Step 3. Check that it works

Do step 2 of `commit-style.md` § The sequence. It also says when to wait for the user.

## Step 4. Commit and push through the main checkout

Commit in the worktree. Then land the commit on `main` through the main checkout. The
`agent-main-checkout` hk step blocks only agent commits there, not merges or pushes.

```bash
git -C <worktree> fetch origin
git -C <worktree> rebase origin/main          # only if main moved; re-test if it did
git -C <worktree> log --format='%G? %h %s' origin/main..HEAD  # every line must start with G
git -C <main> status --short --branch         # must be on main, clean
git -C <main> pull --ff-only
git -C <main> merge --ff-only <type>/<slug>
git -C <main> push origin main
```

After step 5, run `mise run //:wt:rm <type>/<slug>`.

## Finish a merged PR by hand

1. Get the merge commit, and make sure that it is on `main`:

    ```bash
    fjo api repos/Exikle/home-infra/pulls/<number> | jq -r 'select(.merged) | .merge_commit_sha'
    git -C <main> pull --ff-only
    git -C <main> merge-base --is-ancestor <merge_commit_sha> main && echo LANDED
    ```

2. If `land` said that `main` moved just before the merge, run `test-ks` from a new worktree on the
   current `origin/main`, and check that the live deployment works. Note the commit that you tested.
3. Do Step 5. Your commit is the one that you tested in step 2, or else the merge commit. If that
   commit changed nothing that the artifact of the cluster contains, no artifact carries it. Then use
   the newest commit before it that did.
4. Run `mise run //:wt:rm <type>/<slug> --pr <number>`. It refuses if the branch has work that the PR
   did not merge.

## Step 5. Wait for the artifact, then resume

Wait for the `Push OCI Artifact` run on your commit to go green. It is one workflow with an
`Artemis` job and a `Frostlink` job. A cluster's job runs when its `apps/`, `components/` or `flux/`
changed, and both run when something that both clusters read changed (`ci.md`). A skipped job did not
run. Then run `mise run //kube/clusters/artemis:sync-flux ocirepo flux-system` until the
artifact carries your commit:

```bash
kubectl get ocirepository -n flux-system flux-system --context artemis \
  -o jsonpath='{.status.artifact.metadata.org\.opencontainers\.image\.revision}'
# main@sha1:<git sha> — compare against your commit on main
```

A later commit also counts when it contains yours:
`git -C <main> fetch origin && git -C <main> merge-base --is-ancestor <your commit> <artifact commit> && echo CARRIES`.
The same is true for an `ExternalArtifact`.

Use that metadata field, not `.status.artifact.revision`, which is `main@sha256:<OCI digest>`
and never matches a git sha. Do not watch for a change in the digest either: if an earlier sync
already pulled the artifact, it never changes again. Name `flux-system` in the sync. Without the
name, `sync-flux ocirepo` annotates every OCIRepository in the cluster. The artifact names are
`exikle/artemis` and `exikle/frostlink`.

An app Kustomization reads its own `ExternalArtifact` (`app-structure.md` § Per-app artifacts).
If the content of the app changed, wait until that artifact carries your commit too:
`kubectl get externalartifact -n <ns> <app-folder> --context artemis -o jsonpath='{.status.artifact.metadata.org\.opencontainers\.image\.revision}'`.

Then wait until the root and `base` applied that artifact. Until they do, the target still has its
old spec. Both must show the `.status.artifact.revision` of the OCIRepository:

```bash
kubectl get kustomization -n flux-system flux-system base --context artemis \
  -o custom-columns=NAME:.metadata.name,SUSPEND:.spec.suspend,APPLIED:.status.lastAppliedRevision
```

If one of them is suspended and you suspended it, resume it first, the root before `base`. If
another session suspended it, wait. Then resume the target:

```bash
mise run //kube/clusters/artemis:resume-ks <ns> <ks-name>
```

`resume-ks` refuses to wake a child while the root or its owner is still suspended. It also lists
anything else that is suspended. Another agent's test can own those, so resume only yours. A resume before the artifact is rebuilt applies the old revision and
silently reverts what you landed. `✔ applied revision` alone proves nothing. Make sure that the
live object still carries your field.
