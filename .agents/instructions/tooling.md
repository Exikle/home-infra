# Tooling — home-infra

Both clients load this file on every turn (`AGENTS.md` says how). Put what both tools need here.
`AGENTS.md` § The rules that apply to every turn wins over this file.

## mise tasks

Tasks run as `mise run //<folder>:<task>`, where the folder is the path of the task from the repo
root. `mise tasks --all` lists every task with its description. A plain `mise tasks` at the root
lists only the root tasks. Each folder in `[monorepo] config_roots` (`.mise/config.toml`) keeps
its tasks in its own `mise.toml`.

These tasks carry a rule that their name does not show. The same names exist under
`//kube/clusters/frostlink:`.

```bash
mise run //kube/clusters/artemis:test-ks <ns> <ks>...        # suspend root + each ks, then apply-ks each; refuses in the main checkout
mise run --yes //:land <type>/<slug> <cluster>:<ns>/<ks>...  # after the user confirms: rebase, ff-merge, push, wait for artifact, resume, remove worktree
mise run //kube/clusters/artemis:suspend-ks <ns> <ks>        # suspends ONE ks; run it for the root too
mise run //kube/clusters/artemis:apply-ks <ns> <ks>          # render and apply live; suspends nothing
mise run //kube/clusters/artemis:resume-ks <ns> <ks>         # resume ONE ks; root first, then the target
mise run //kube/clusters/artemis:diff-ks <ns> <ks>           # read-only diff of a local render vs live; exit 1 = differs
mise run //kube/clusters/artemis:sync-flux <res> [name]      # force-sync hr|ks|gitrepo|ocirepo|es; without a name it hits every one
mise run //kube/clusters/artemis:render-ks <ns> <ks>         # offline validation with flate; hidden from mise tasks. The root uses flux build against the live cluster
mise run --yes //kube/clusters/artemis:scale-workload <ns> <deploy|sts>/<name> <n>  # the guard blocks bare kubectl scale
mise run //kube/clusters/artemis:prune-pods                  # deletes every pod not Running, Pending included
mise run //kube/clusters/frostlink/talos:upgrade <version>   # Frostlink: upgrades the one node, a full outage
mise run //ai:lint-agents                                    # audit this repo's own agent config
mise run //:wt:new <type>/<slug>                             # worktree + branch from the local main (AGENTS.md rule 7)
mise run //:wt:rm <type>/<slug>                              # refuses unless the branch is an ancestor of main
```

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
at `base.toml` and `cluster.toml` in <https://git.dcunha.io/exikle/mise-config>. Edit those
tools there. `talos` is pinned locally to the running cluster version. `kubectl`, `helmfile`,
`op`, `gum` and `kustomize` are installed globally. The `LANG` and `LC_ALL` pin to `C.UTF-8` keeps
ansible starting on this box. Do not remove it.

## Git hooks

`hk.pkl` configures the pre-commit and commit-msg hooks and `hk check` / `hk fix`. No CI runs it.
Install it once per clone with `hk install --mise`. Worktrees share the install. `hk check --all`
runs every check, and `HK_SKIP_STEPS=<name>` skips one step.

## MCP servers

There are two agentgateway tiers, plus memini. `ai-ops` is the privileged tier (k8s, Flux,
Forgejo, GitHub, Home Assistant). `ai-general` holds read and lookup tools (Grafana, SearXNG,
VictoriaLogs, Context7, the media apps). To see which target is in which tier, run
`grep -n -B1 'name:' kube/clusters/artemis/apps/cortex/agentgateway/mcp/agentgatewaybackend.yaml`.

The server prefix of a tool name changes per client (Claude Code `mcp__<server>__<tool>`,
opencode `<server>_<tool>`). Inside a server, tools are `<target>_<tool>` (for example
`victoria-logs_query`). Match on those parts, not on a full name copied from a doc.

- For read-only inspection of Artemis, use the k8s MCP tools, not `kubectl`.
- Outside a task, pass the context on both clusters, after the verb:
  `kubectl get ... --context artemis` or `kubectl get ... --context frostlink`, so that
  `Bash(kubectl get:*)` still matches. For Talos on Frostlink, use
  `talosctl ... --talosconfig kube/clusters/frostlink/talosconfig`. The tool calls of an agent do
  not get the kubeconfig of a mise shell.
- Use the SearXNG tools for web lookups, not a built-in web-search tool.
- Five files on this machine register the MCP tiers. If you change a tier, edit all five
  (`memory-config.md` § Five registration files).

## Subagents

When you brief a subagent, name the forbidden verbs in those words: "do not commit, do not push,
do not run `mise run //kube/clusters/artemis:apply-ks`". "Follow the repo conventions" is not
enough. For Frostlink, also write "use `kubectl --context frostlink`, not the MCP tools", or the
agent reports the state of Artemis as the state of Frostlink.
