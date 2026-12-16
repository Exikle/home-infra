# Memory & MCP Configuration

This file describes how AI agents get tools and long-term memory in this repo. Update it when the
MCP layout or the memory system changes.

---

## Registration files

Dotfiles merges the user registrations into `~/.claude.json` from
`~/.dotfiles/home/config/agents/mcp.json`, and into `~/.codex/config.toml` from
`~/.dotfiles/home/codex/config.toml` (the `[dotfiles]` entries in `~/.dotfiles/mise.toml`).
The shared OpenCode plugin has its own configuration in
`~/.dotfiles/home/config/opencode/plugins/mcp.js`.

- `.mcp.json` gives Claude Code one registration for each gateway MCP server.
- `opencode.json` registers no MCP server. The dotfiles plugin
  `~/.config/opencode/plugins/mcp.js` registers the gateway servers and memini.
- `~/.claude/local-marketplace/dcunha-tools/.mcp.json` is the local Claude Code marketplace
  registration. Update it on the machine where it exists.
- Windows Zed keeps its registrations and keys in `%APPDATA%/Zed/settings.json`.

Claude Code, Codex and OpenCode run `ai-mcp-headers` with `ops` or `general`. The helper reads
`~/.config/ai-mcp/<tier>.key` and returns an `x-api-key` header. If a key rotates, run
`ai-mcp-keys` to refresh the key files. Do not register the endpoints in `opencode.json` with
`{env:…}` keys. Paseo starts OpenCode without mise, so those variables are empty there, and the
plugin skips any server that the repo already registers.

`mise run //ai:env` writes this repo's gitignored `.env` file from 1Password. The task in
`ai/mise.toml` lists the keys it writes. `AGENTGATEWAY_API_KEY` is the model key that
`scripts/eval-instructions.py` uses at `https://ai.dcunha.io/v1`.

Claude Code gets memini from its plugin. OpenCode gets the `memory_*` tools from `mcp.js`, which
registers memini with no namespace header. memini's own OpenCode plugin
(`@eleboucher/opencode-memini`, pinned in the dotfiles `opencode.jsonc`) does the handshake and
sets the MCP `X-Memini-Namespace` header itself, and it adds recall before each turn. Both get the
namespace from the server (§ Namespace Topology). Do not set `X-Memini-Namespace` in
`opencode.json`.

---

## `.mcp.json` — Claude Code MCP Servers

This file is at the repo root. It registers the MCP servers of this project for Claude Code
sessions. Claude Code loads it together with the servers at user scope in `~/.claude.json` and
the servers from Claude Code plugins.

```json
{
    "mcpServers": {
        "grafana": {
            "type": "http",
            "url": "https://ai.dcunha.io/mcp/grafana",
            "headersHelper": "/home/exikle/.local/bin/ai-mcp-headers general"
        }
    }
}
```

The registration name is the server name in `https://ai.dcunha.io/mcp/<server>`. Use the
[gateway reference](cortex-mcp.md#the-shape-of-the-thing) to find the key of each server.

If a server is down, its registration fails to connect, and the client shows no tools for it.
To read the gateway log, run this command.

```bash
kubectl logs -n cortex -l app.kubernetes.io/name=agentgateway --tail=200 --context artemis
```

The gateway configuration is in `kube/clusters/artemis/apps/cortex/agentgateway/`. The MCP
servers are in `kube/clusters/artemis/apps/cortex/mcp/app/<name>/`.

Update this section when someone changes an MCP registration.

---

## memini — Cross-Session Memory

`memini` gives semantic long-term memory for this project. Claude Code gets it as a plugin, so it
is not in `.mcp.json`. The client adds a prefix to the tool names, so never hardcode a full name.
List the tools and match on the `memory_*` part. opencode gets it as described in
§ Registration files.

An explicit `X-Memini-Namespace` header wins over what the server works out. Neither client
reports an error, so a hardcoded header silently splits reads and writes across two namespaces.
The Windows Zed configuration still has the flat `Artemis-Cluster`, so it writes to a place that
nothing reads.

- Load: when you start work on a topic that can have prior history, call `memory_recall`,
  `memory_answer` or `memory_briefing`. Read the `scope_header` of the briefing. If it says
  `default`, the namespace did not resolve, and everything you recall belongs to the wrong
  project.
- Save: after a non-obvious discovery, call `memory_remember`. Examples are a quirk, a failure
  mode, or a workaround that takes real effort to work out again.
- What goes to memini and what goes to `.agents/`: `session.md` (always loaded) wins.

The `memini` app (embeddings and storage) runs in the cluster at
`kube/clusters/artemis/apps/cortex/memini/`. The plugin talks to this service. The app is
separate from the plugin and client side above. It embeds with `qwen3-embedding` and reranks with
`jina-reranker`. Both are `llmkube` models in `cortex`. `MEMINI_BACKEND` is `postgres` (shared
CNPG).

Memini does not require an API key. `https://memini.dcunha.io` is on the internal gateway only.

Update this doc when the scoping model of the memini plugin changes, or when the in-cluster
deployment moves to another namespace.

---

## Recall & Write-Path Tuning

The tuning values and the reason for each one are in `memini-tuning.md`.

---

## Namespace Topology

Namespaces are automatic. No repo is pinned by hand. The server works out each namespace from the
git remote, as `owner/repo`, because the memini HelmRelease sets
`MEMINI_CLIENT_DEFAULTS: '{"namespace_scope":"owner_tree"}'`. The layout follows the Forgejo
owners:

```text
Exikle/                     facts shared by every repo of the owner (Forgejo, Renovate, 1Password, mise)
├── Exikle/home-infra       this repo, both clusters
└── Exikle/<repo>           every other repo, named from its remote
nightport/<repo>            repos in the nightport org (nightport/Dogear)
personal/exikle             follows the user everywhere (MEMINI_HOME)
exikle                      sessions started in $HOME (not a git repo, named from the folder)
homelab/hermes              the retired hermes agent, kept as history
personal/opencode-home      notes from sessions with no repo (gaming, benchmarks)
```

The precedence is pin, then `MEMINI_NAMESPACE`, then the derived name (`nsresolve.Resolve` in
memini). With no pins and no `MEMINI_NAMESPACE`, the derived name always applies. The owner and
the repo keep their case. Pin keys were lowercased, which hid this:

- A clone whose remote says `exikle/<repo>` derives `exikle/<repo>`, a second namespace. Its parent
  is `exikle`, the `$HOME` namespace, not `Exikle`. Every clone must use the canonical
  `https://git.dcunha.io/Exikle/<repo>.git` remote. To find the clones that do not, run
  `rg -l 'git.dcunha.io[:/]exikle/' ~/*/.git/config`.
- A repo that moves to another owner or gets a new name derives a new namespace. Move its
  memories with `POST /v1/namespaces/move` (header `X-Memini-Namespace: <old>`, body
  `{"to": "<new>"}`). The move keeps the ids and repoints the links and any pins.

`dotfiles/home/claude/settings.json`, `home/config/fish/conf.d/memini.fish` and the Paseo daemon
unit set `MEMINI_BASE_URL`, `MEMINI_HOME` (`personal/exikle`) and `MEMINI_RECALL_BUDGET_MS`. None
sets `MEMINI_NAMESPACE` or `MEMINI_NAMESPACE_PREFIX`. Codex never does a handshake: its MCP entry
sends `MEMINI_HOME` as both headers, so Codex reads and writes `personal/exikle` only.

The client works out the namespace once per MCP connection, and the hooks again every 10 minutes.
After a namespace move, restart the running sessions (opencode, Claude Code and the Paseo
daemon). Until then the hooks and the MCP tools can point at different namespaces, and nothing
reports an error.

### How the cascade actually flows

| Direction             | What crosses                                              |
| --------------------- | --------------------------------------------------------- |
| child → parent (up)   | durable tiers, read-only, always on under `scope: "full"` |
| parent → child (down) | only via a per-call `scope: "everywhere"`                 |
| sibling → sibling     | nothing, which is why the explicit links still exist      |
| any write             | stays put unless `visibility:` names an ancestor          |

`Exikle/home-infra` keeps explicit links to `Exikle/containers` and `Exikle/fingerjoin`. The
shared parent does not replace them, because siblings inherit nothing from each other. To list
the links, use `GET /v1/links` (`X-Memini-Namespace: Exikle/home-infra`). The read set of
`Exikle/home-infra` is the repo, `Exikle`, `personal/exikle` and the two links
(`GET /v1/namespaces/readset`).

### Write routing — the rule

The default project visibility is correct for almost everything. Use `visibility: "Exikle"` only
when the fact is true for every repo of the owner (a Forgejo, Renovate, 1Password or mise quirk).
Every repo reads the parent, so a cluster fact there is noise in every other repo's recall.

| Fact                                                                | Goes to             |
| ------------------------------------------------------------------- | ------------------- |
| `miroir` replica settings, `apply-ks` suspend behaviour             | `Exikle/home-infra` |
| openebs-zfs restore mechanics, the towonel edge                     | `Exikle/home-infra` |
| The clusters differ. Artemis uses `miroir`, Frostlink `openebs-zfs` | `Exikle/home-infra` |
| Canonical Forgejo remote is `Exikle` with a capital E               | `Exikle`            |
| A Renovate or Forgejo Actions quirk                                 | `Exikle`            |
| "prefers to confirm before merging to main"                         | `personal/exikle`   |

Use this test. If the sentence is about this repo or its clusters, it is project-level. If it is
true in any of the owner's repos, it goes to `Exikle`. If it is about the user, it goes to
`personal/exikle`.

### History and checks

- 2026-12-16: the hand-made layout (`homelab/<repo>` and `personal/<repo>` through 54 pins) was
  replaced by `owner_tree`. Every pin was deleted. The memories moved with
  `POST /v1/namespaces/move`: `homelab/home-infra`, `personal/homelab`, `personal/home-infra`
  and `home-infra` into `Exikle/home-infra`, each other repo into `Exikle/<repo>`, and
  `personal/JeluGo` into `nightport/Dogear`. About 60 facts about Forgejo, Renovate, 1Password and
  mise went from `Exikle/home-infra` up to `Exikle` with `POST /v1/memories/{id}/reassign`.
- A namespace named like a folder basename (`home-infra`, `dotfiles`) means a client did not send
  its git remote, so the server fell back to the folder name
  ([#2757](https://git.dcunha.io/Exikle/home-infra/issues/2757), closed). Before you assume that
  the memories of a project are gone, read `GET /v1/namespaces`.
- Make sure of the scope. Do not assume it. The briefing `Scope:` line names the namespace and its
  parents. A recall hit with no `from` field is from the session's own namespace.
- `homelab/hermes` came from the deployment, not a pin. The hermes HelmRelease set
  `MEMINI_NAMESPACE: homelab/hermes` until hermes was retired (`1550c2786`). Its memories stay in
  `homelab/hermes`. No repo reads it.
