# Commit Style — home-infra

Commit hygiene and the message format are global (`~/.agents/AGENTS.md`). `AGENTS.md` rule 1
wins over this file. This file covers the sequence.

## Two-identity signing model

| How the commit lands on main              | Signed by                         |
| ----------------------------------------- | --------------------------------- |
| Pushed directly (Exikle)                  | Exikle's personal SSH signing key |
| Squash-merged PR (Exikle, Renovate, bots) | git.dcunha.io Instance (SSH key)  |

A squash merge creates a new commit on the server, so Forgejo signs it, not Exikle's key.

Three Forgejo bots share the automation (#3843). The roles make the history easy to read. They are
not permission limits: each bot is an admin collaborator on every `Exikle/*` repo.

| Bot      | Role                                                                     |
| -------- | ------------------------------------------------------------------------ |
| dawn-bot | Dependencies and plumbing: Renovate, forgesync, Flux commit statuses, CI |
| day-bot  | Agents: the gateway Forgejo MCP and `fjo` in T3 issue builds             |
| dusk-bot | Gatekeeper: agent-dispatch merges and labels, kritika login              |

On GitHub, the bot apps are `dawn-pal[bot]` and `day-pal[bot]`. Renovate commits as
`dawn-pal[bot]`.

## PR or direct push

- **A feature is one PR.** Put everything that belongs to it in that PR: the change, its docs, its
  tests and the related cleanup. It lands as one squash commit.
- **A tiny fix or a docs-only change** goes straight to `main`.
- **An unrelated fix** that you find on the way gets its own PR or push.
- **Steps that must go live in order** are separate commits in the same PR. Test them live from the
  branch, one at a time. If a step works only after an earlier one is on `main`, put it in a small
  follow-up PR that links the first one.

## The sequence

1. From your worktree, run `mise run //kube/clusters/<cluster>:test-ks <ns> <ks>...`. It suspends
   each Kustomization that you name, applies each one from the worktree, and prints what it
   suspended. The root and `base` keep running, so agents can test different apps at the same
   time.
2. Check that the live deployment works: the Kustomization and HelmRelease are Ready, the pods
   are Ready, the logs show no new errors, and the feature itself answers (the route, the API,
   the job). A running pod alone is not proof. The Kustomization of a new app does not exist until it
   is on `main`, so check that one after `land`. If the user has not given a go-ahead for this
   scope, show the result and wait for it.
3. For a direct push, commit in the worktree. Then run
   `mise run --yes //:land <type>/<slug> <cluster>:<ns>/<ks>...` and name every cluster and
   Kustomization that you tested. `land` rebases if needed, pushes, waits for the artifact of
   each cluster and for the root and `base` to apply it, resumes each target, and removes the
   worktree.

For a PR, the order is different, because you test the exact commit that merges:

1. Commit on the branch, push it, and open the PR. Its description says what changes, the risk, how
   you test it and how to undo it. If one revert would undo ordered steps in an unsafe way, write
   the safe undo order.
2. Wait for the required checks, and fix what Kritika finds. A low score fails the check only on the
   PRs of bots, so read the score and the comments on your own PR. Merge at 4/5 or more.
3. Do steps 1 and 2 above from that commit, with a clean worktree. If you change anything, commit
   it, push it, and start again at the checks.
4. Run the same `land` command with `--pr <number>`. It squash-merges only the commit that is in
   your worktree, and only when the required checks are green. It also runs `hk check` and a
   secret scan on the PR and checks its title, because no server check does.

A PR that deploys nothing (docs, scripts, CI) needs no live test and no `land`. Merge it with the
`fjo pr merge` command in `renovate.md` § Merging a batch, which names the checked commit. Leave out
`--delete-branch`, because the branch is still open in your worktree. First run
`mise exec -- hk check --from-ref origin/main --to-ref HEAD` in the worktree. After the merge, update
the main checkout and run `mise run //:wt:rm <type>/<slug> --pr <number>`. That keeps the remote
branch. If no other open PR has it as head or base, delete it with
`git push --force-with-lease=<type>/<slug>:<MERGED_HEAD_SHA> origin --delete <type>/<slug>`, which
refuses when the branch has later commits.

Start the T3 worktree thread from `origin/main`, not the local `main`. A test from a stale tree
reverts newer Renovate bumps live.
If `land` says "main moved under your test, re-test", test again. For a PR, first merge
`origin/main` into the branch, push it, and wait for the checks. The squash hides that merge.

Do not resume a Kustomization until the root and `base` applied your commit. A resume right after
the push applies the old revision and reverts your change. If a task fails or `land` stops halfway
during a direct push, follow the manual Steps 0 to 5 in `landing.md`. For a PR, look first whether it
is merged. If it is not, fix the cause and run `land --pr` again. Never push its commits to `main`,
because that skips the checks that stopped it. If it is merged, follow § Finish a merged PR by hand
there.

## Go-ahead

A go-ahead is the user approving a scoped change: a reviewed plan, "do it", or "land it". It
covers every step inside that scope: the status reads, `test-ks`, the checks in step 2, the
commit, the PR and its merge, `land`, and the checks after `land`. Do these without asking again, and
do not hand a read or a task to the user to run. Report once, at the end, with the evidence.

Stop and ask only when:

- a check fails, or the live state is not what the plan expected
- the next step is outside the approved scope (another app, another cluster, a new resource)
- a guard blocks the step (`AGENTS.md`, last paragraph of § The rules)
- the change could take down a public site or lose data, and the user has not approved that risk
- the change restarts a Frostlink core pod or reboots its node (§ Frostlink)

## Frostlink

The sequence is the same with the Frostlink tasks. Name the target as `frostlink:<ns>/<ks>` in
`land`, and use `--context frostlink`.

- A change to an app's `base/` or `ks.yaml`, or under `kube/base/` or `kube/components/`, reaches
  both clusters. Run `test-ks` on both,
  check each one, and give `land` a target for each cluster.
- Frostlink is one node. A change that restarts a core pod (Cilium, CoreDNS, the Envoy front
  door) is an outage of every public site. Say so in the commit, and test it with the user
  watching.

## Squash rules

- One commit on `main` per distinct feature or fix. The commits inside a PR do not matter, because
  the PR title becomes the commit subject. Write the title as a commit subject.
- A correction before a direct push (wrong port, typo, image tag, ExternalSecret mismatch): amend
  the local commit.
- A discovery after it landed: a new commit or PR.

Renovate PRs squash-merge on their own. `renovate.md` § Merging a batch has the manual merge and
its batching trap, and it wins.
