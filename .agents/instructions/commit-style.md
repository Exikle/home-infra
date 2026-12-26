# Commit Style — home-infra

Commit hygiene and the message format are global (`~/.agents/AGENTS.md`). `AGENTS.md` rule 1
wins over this file. This file covers the sequence.

## Two-identity signing model

| Identity               | How commits land on main            | Signed by                         |
| ---------------------- | ----------------------------------- | --------------------------------- |
| Exikle (Dixon D'Cunha) | Push directly to main after testing | Exikle's personal SSH signing key |
| Renovate / dawn-bot    | Squash-merged PR                    | git.dcunha.io Instance (SSH key)  |

A squash merge creates a new server-side commit that Exikle's local key cannot sign. So Exikle's
own work never goes through a PR. PRs are for Renovate only.

Three Forgejo bots share the automation (#3843). The roles make the history easy to read. They are
not permission limits: each bot is an admin collaborator on every `Exikle/*` repo.

| Bot      | Role                                                                          |
| -------- | ----------------------------------------------------------------------------- |
| dawn-bot | Dependencies and plumbing: Renovate, forgesync, Flux commit statuses, CI      |
| day-bot  | Agents: the gateway Forgejo MCP and `fjo` in T3 issue builds                  |
| dusk-bot | Gatekeeper: agent-dispatch merges and labels, the daily digest, kritika login |

On GitHub, the bot apps are `dawn-pal[bot]` and `day-pal[bot]`. Renovate commits as
`dawn-pal[bot]`.

## The sequence

1. From your worktree, run `mise run //kube/clusters/<cluster>:test-ks <ns> <ks>...`. It suspends
   each Kustomization that you name, applies each one from the worktree, and prints what it
   suspended. The root and `base` keep running, so agents can test different apps at the same
   time.
2. Check that the live deployment works: the Kustomization and HelmRelease are Ready, the pods
   are Ready, the logs show no new errors, and the feature itself answers (the route, the API,
   the job). A running pod alone is not proof. If the user has not given a go-ahead for this
   scope, show the result and wait for it.
3. Commit in the worktree. Then run
   `mise run --yes //:land <type>/<slug> <cluster>:<ns>/<ks>...` and name every cluster and
   Kustomization that you tested. `land` rebases if needed, pushes, waits for the artifact of
   each cluster and for the root and `base` to apply it, resumes each target, and removes the
   worktree.

Start the T3 worktree thread from `origin/main`, not the local `main`. A test from a stale tree
reverts newer Renovate bumps live.
If `land` says "main moved under your test, re-test", test again.

Do not resume a Kustomization until the root and `base` applied your commit. A resume right after
the push applies the old revision and reverts your change. If a task fails or `land` stops halfway,
follow the manual Steps 0 to 5 in `landing.md`.

## Go-ahead

A go-ahead is the user approving a scoped change: a reviewed plan, "do it", or "land it". It
covers every step inside that scope: the status reads, `test-ks`, the checks in step 2, the
commit, `land`, and the checks after `land`. Do these without asking again, and do not hand a
read or a task to the user to run. Report once, at the end, with the evidence.

Stop and ask only when:

- a check fails, or the live state is not what the plan expected
- the next step is outside the approved scope (another app, another cluster, a new resource)
- a guard blocks the step (`AGENTS.md`, last paragraph of § The rules)
- the change restarts a Frostlink core pod or reboots its node (§ Frostlink)

## Frostlink

The sequence is the same with the Frostlink tasks. Name the target as `frostlink:<ns>/<ks>` in
`land`, and use `--context frostlink`.

- A change under `kube/base/` or `kube/components/` reaches both clusters. Run `test-ks` on both,
  check each one, and give `land` a target for each cluster.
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
