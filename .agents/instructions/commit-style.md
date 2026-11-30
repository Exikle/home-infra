# Commit Style — home-infra

Commit hygiene and the message format are global (`~/.agents/AGENTS.md`). `AGENTS.md` rule 1
wins over this file. This file covers the sequence.

## Two-identity signing model

| Identity               | How commits land on main            | Signed by                         |
| ---------------------- | ----------------------------------- | --------------------------------- |
| Exikle (Dixon D'Cunha) | Push directly to main after testing | Exikle's personal SSH signing key |
| Renovate / dusk-bot    | Squash-merged PR                    | git.dcunha.io Instance (SSH key)  |

A squash merge creates a new server-side commit that Exikle's local key cannot sign. So Exikle's
own work never goes through a PR. PRs are for Renovate only.

## The sequence

1. From your worktree, run `mise run //kube/clusters/<cluster>:test-ks <ns> <ks>...`. It suspends
   the root and each Kustomization that you name, applies each one from the worktree, and prints
   what is still suspended.
2. Wait until the user tells you that the live deployment works. A running pod is not
   confirmation.
3. Commit in the worktree. Then run
   `mise run --yes //:land <type>/<slug> <cluster>:<ns>/<ks>...` and name every cluster and
   Kustomization that you tested. `land` rebases if needed, pushes, waits for the artifact of
   each cluster, resumes the root and then each target, and removes the worktree.

Pull the main checkout (`git -C <main> pull --ff-only`) before `mise run //:wt:new`. The task
branches from the local `main`, and a test from a stale tree reverts newer Renovate bumps live.
If `land` says "main moved under your test, re-test", test again.

Do not resume a Kustomization until the artifact carries your commit. A resume right after the
push applies the old revision and reverts your change. If a task fails or `land` stops halfway,
follow the manual Steps 0 to 5 in `landing.md`.

## Frostlink

The sequence is the same with the Frostlink tasks. Name the target as `frostlink:<ns>/<ks>` in
`land`, and use `--context frostlink`.

- A change under `kube/base/` or `kube/components/` reaches both clusters. Run `test-ks` on both,
  get the user's confirmation on each, and give `land` a target for each cluster.
- Frostlink is one node. A change that restarts a core pod (Cilium, CoreDNS, the Envoy front
  door) is an outage of every public site. Say so in the commit, and test it with the user
  watching.

## Squash rules

- One commit per distinct feature or fix.
- A correction before the push (wrong port, typo, image tag, ExternalSecret mismatch): amend the
  local commit.
- A discovery after the push: a new commit on main.

Renovate PRs squash-merge on their own. `renovate.md` § Merging a batch has the manual merge and
its batching trap, and it wins.
