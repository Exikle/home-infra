# Tooling — home-infra

Both clients load this file on every turn (`AGENTS.md` says how). Put what both tools need here.
`AGENTS.md` § The rules that apply to every turn wins over this file.

## mise tasks

Tasks run as `mise run //<folder>:<task>`, where the folder is the path of the task from the repo
root. `mise tasks --all` lists every task with its description. A plain `mise tasks` at the root
lists only the root tasks. Each folder in `[monorepo] config_roots` (`.mise/config.toml`) keeps
its tasks in its own `mise.toml`.

Some tasks live in shared files. They still run under each cluster's path, with that cluster's
`KUBECONFIG` and `KUBE_CONTEXT`:

- `kube/clusters/tasks.toml`: the Kustomization, HelmRelease, PVC and pod tasks of both clusters.
- `kube/clusters/bootstrap-tasks.toml`: the `base` and `apps` bootstrap stages. Each cluster's bootstrap
  `mise.toml` sets `BOOTSTRAP_FIELD_MANAGER`.
- `kube/clusters/talos-tasks.toml`: the hidden `talos-endpoint` helper.
- `kube/clusters/tasks/frostlink/`: Frostlink file tasks (`restore-pvc`).
- `.mise/tasks/`: root file tasks (`land`).

A cluster `mise.toml` loads its shared files with `[task_config] includes`. That list replaces
the default task folders, and the root's `[task_config]` cascades to child roots. So every
`talos/` and `bootstrap/` config sets its own `includes`, `[]` if it has none. Otherwise it
inherits the cluster's list and lists the cluster tasks a second time. A file task needs the
executable bit and its own `set -euo pipefail`, because the shared `shell` does not apply to it.

These tasks carry a rule that their name does not show. The same names exist under
`//kube/clusters/frostlink:`.

```bash
mise run //kube/clusters/artemis:test-ks <ns> <ks>...        # suspend each ks, then apply-ks each; the root keeps running; refuses in the main checkout
mise run --yes //:land <type>/<slug> <cluster>:<ns>/<ks>...  # after the checks pass (commit-style.md § Go-ahead): rebase, ff-merge, push, wait for artifact, root and base, resume, remove worktree; --pr <number> squash-merges the PR instead
mise run //kube/clusters/artemis:suspend-ks <ns> <ks>        # suspends ONE ks; the root and base do not undo it
mise run //kube/clusters/artemis:apply-ks <ns> <ks>          # render and apply live; suspends nothing
mise run //kube/clusters/artemis:resume-ks <ns> <ks>         # resume ONE ks; refuses while the root or its owner is suspended
mise run //kube/clusters/artemis:diff-ks <ns> <ks>           # read-only diff of a local render vs live; exit 1 = differs
mise run //kube/clusters/artemis:sync-flux <res> [name]      # force-sync hr|ks|gitrepo|ocirepo|es; without a name it hits every one
mise run //kube/clusters/artemis:render-ks <ns> <ks>         # offline validation with flate; hidden from mise tasks. The root uses flux build against the live cluster
mise run --yes //kube/clusters/artemis:scale-workload <ns> <deploy|sts>/<name> <n>  # the guard blocks bare kubectl scale
mise run //kube/clusters/artemis:prune-pods                  # deletes every pod not Running, Pending included
mise run //kube/clusters/frostlink/talos:upgrade <version>   # Frostlink: upgrades the one node, a full outage
mise run //ai:lint-agents                                    # audit this repo's own agent config
mise run //:wt:setup                                         # copy .worktreeinclude files into a new worktree (AGENTS.md rule 7)
mise run //:wt:rm <type>/<slug>                              # refuses unless the branch is an ancestor of main; --pr <number> checks the squash-merged PR instead
mise run //nix:install <ip>                                  # hestia: nixos-anywhere ERASES the disk in disk-config.nix
```

- `snapshot-pvc <ns> <policy>` waits until the snapshot finishes. With only a namespace, or with
  no arguments, it starts a snapshot of every policy in scope and does not wait.
- `restore-pvc` takes different arguments on each cluster. On Frostlink it deletes the PVC. Read
  `openebs-zfs.md` § Restore before you run it there. On Artemis it restores in place and scales
  the app to zero while it runs.
- Frostlink has no `check-postgres`, `apply-node`, `reboot-node` or `reset-node`.
  `talos:upgrade` is its only upgrade path, and it reboots the only node. `talos:patch-node`
  applies a delta patch (run `talos:diff-patch` first), and if the patch reboots, the cluster
  goes down.
- A task that asks first stops in a non-interactive shell with exit 1
  (`task requires confirmation but there was nobody to ask`). Put `--yes` before the task path:
  `mise run --yes //kube/clusters/artemis/talos:apply-node <node>`. Do not pipe `printf 'y\n'`
  into it, because the permission classifier blocks that form.

## mise

The configuration is `.mise/config.toml`, not `.mise.toml`. There is no `mise.lock`, on purpose:
`lockfile = false` is set there and globally, and every tool is an exact pin that Renovate bumps.
mise verifies signatures at install through its default settings (`aqua.cosign`, `aqua.slsa`,
`github_attestations`, shown by `mise settings --all`).
Shared tools (hk, uv, python, flate, oxfmt and others) come from the `include` lines that point
at `base.toml` and `cluster.toml` in <https://git.dcunha.io/nightport/mise-config>. Edit those
tools there. `talos` is pinned locally to the running cluster version. `kubectl`, `helmfile`,
`op`, `gum` and `kustomize` are installed globally. The `LANG` and `LC_ALL` pin to `C.UTF-8` keeps
ansible starting on this box. Do not remove it.

## Git hooks

`hk.pkl` configures the pre-commit and commit-msg hooks and `hk check` / `hk fix`. No CI runs it.
Install it once per clone with `hk install --mise`. Worktrees share the install. `hk check --all`
runs every check, and `HK_SKIP_STEPS=<name>` skips one step.

## MCP servers

Clients register each MCP server on its own agentgateway path, `https://ai.dcunha.io/mcp/<name>`.
The [gateway reference](../references/cortex-mcp.md#the-shape-of-the-thing) lists the servers
and the key (`ops` or `general`) of each one.

Each tool name includes its server. For example, Claude Code shows the VictoriaLogs query tool as
`mcp__victoria-logs__query`. OpenCode calls it as `tools["victoria-logs"].query(...)` inside its
`execute` tool. Use its `search` to find the exact path.

- Pick the server by question: a CRD field or schema → `flux-schema-catalog`; what Flux is
  doing now (a reconcile, a trace) → `flux`; metrics over time → `grafana`; logs over time →
  `victoria-logs`.
- For read-only inspection of Artemis, try the k8s MCP tools first. If the MCP account cannot
  read a resource (`forbidden`), run `kubectl get`, `describe` or `logs` with `--context artemis`
  yourself. Do not ask the user to run a read.
- Outside a task, pass the context on both clusters, after the verb:
  `kubectl get ... --context artemis` or `kubectl get ... --context frostlink`, so that
  `Bash(kubectl get:*)` still matches. For Talos on Frostlink, use
  `talosctl ... --talosconfig kube/clusters/frostlink/talosconfig`. The tool calls of an agent do
  not get the kubeconfig of a mise shell.
- Use the `searxng` tools for web lookups.
- If you change an endpoint, use the [registration file list](../references/memory-config.md#registration-files)
  to find the configuration for each client.

## Subagents

A subagent here diagnoses and reports; it does not apply. A live change needs the user's
go-ahead, which a subagent cannot get, so the lead applies.

When you brief a subagent, name the forbidden verbs in those words: "do not commit, do not push,
do not run `mise run //kube/clusters/artemis:apply-ks`". "Follow the repo conventions" is not
enough. For Frostlink, also write "use `kubectl --context frostlink`, not the MCP tools", or the
agent reports the state of Artemis as the state of Frostlink.
