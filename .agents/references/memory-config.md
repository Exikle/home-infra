# Memory & MCP Configuration

This file describes how AI agents get tools and long-term memory in this repo. Update it when the
MCP layout or the memory system changes.

---

## Registration files

Dotfiles renders the user registrations in `~/.claude.json` and `~/.codex/config.toml`
from `~/dotfiles/home/agents/mcp/servers.json`. Edit that source to change either client.
The shared OpenCode plugin has its own configuration in
`~/dotfiles/home/config/opencode/plugins/mcp.js`.

- `.mcp.json` gives Claude Code the six registrations for this repo.
- `opencode.json` registers no MCP server. The dotfiles plugin
  `~/.config/opencode/plugins/mcp.js` registers the six endpoints and memini.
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
runs `memini-mcp-headers` in the project folder. memini's own OpenCode plugin
(`@eleboucher/opencode-memini`, set in the dotfiles `opencode.jsonc`) adds recall before each
turn. Both ask the memini server for the namespace, so the server's pin for this repo
(`homelab/home-infra`) applies. Do not set `X-Memini-Namespace` in `opencode.json`.

---

## `.mcp.json` — Claude Code MCP Servers

This file is at the repo root. It registers the MCP servers of this project for Claude Code
sessions. Claude Code loads it together with the servers at user scope in `~/.claude.json` and
the servers from Claude Code plugins.

```json
{
    "mcpServers": {
        "observe": {
            "type": "http",
            "url": "https://ai.dcunha.io/observe/mcp",
            "headersHelper": "/home/exikle/.local/bin/ai-mcp-headers general"
        }
    }
}
```

The client uses the server name in `https://ai.dcunha.io/<server>/mcp`. Use the
[gateway reference](cortex-mcp.md#the-shape-of-the-thing) to find the tools and key for each
endpoint. Hermes uses its dedicated `/agent/mcp` endpoint.

If a target is down, the gateway leaves its tools out of the endpoint's list
(`failureMode: FailOpen`). To see which tools are available, list them in the client.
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
List the tools and match on the `memory_*` part. opencode gets it as a remote MCP server in
`opencode.json`. That file pins the namespace with an explicit `X-Memini-Namespace` header.

An explicit `X-Memini-Namespace` header wins over the server-side pin. Neither client reports an
error. So a header that is out of date silently splits reads and writes across two namespaces.
`opencode.json` pins `homelab/home-infra`. The Windows Zed configuration still has the flat
`Artemis-Cluster`, so it writes to a place that nothing reads.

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

Update this doc when the scoping model of the memini plugin changes, or when the in-cluster
deployment moves to another namespace.

---

## Recall & Write-Path Tuning

The tuning values and the reason for each one are in `memini-tuning.md`.

---

## Namespace Topology

Namespaces are hierarchical. The layout is:

```text
homelab/                    shared across the infrastructure repos
├── homelab/home-infra      this repo, both clusters (Frostlink moved in on 2026-11-16)
├── homelab/hermes          the hermes agent (set by MEMINI_NAMESPACE, not a pin)
└── homelab/<repo>          any other repo that runs servers or the network, pinned by hand
personal/exikle             follows the user everywhere (MEMINI_HOME)
personal/<repo>             every other repo — the default for an unpinned repo
```

Resolution uses a server-side pin (`GET`/`PUT /v1/pins`). So the pin is the same on every
machine, and every client (hooks, MCP tools, CLI) agrees.

Each repo has two pin keys, not one. A remote pin alone does not cover a checkout with no remote,
or a probe that sees only a path:

| Key                                           | → namespace          |
| --------------------------------------------- | -------------------- |
| `remote:git.dcunha.io/exikle/home-infra`      | `homelab/home-infra` |
| `path:/home/exikle/Artemis-Cluster`           | `homelab/home-infra` |
| `remote:git.dcunha.io/exikle/artemis-cluster` | `homelab/home-infra` |
| `remote:git.dcunha.io/exikle/frostlink`       | `homelab/home-infra` |
| `path:/home/exikle/frostlink`                 | `homelab/home-infra` |

On 2026-11-14 the repo was renamed from `Artemis-Cluster` to `home-infra`. Its memories moved
from `homelab/Artemis-Cluster` to `homelab/home-infra`. The old remote key stays, so a checkout
with the old remote still resolves. On 2026-11-15 the checkout folder moved to `~/home-infra`.
There is no `path:` key for the new folder, because the remote key covers it. The `path:` keys
are for old checkout folders. Remote keys are lowercase. memini matches them
against a normalized remote.

`dotfiles/home/claude/settings.json` (symlinked to `~/.claude/settings.json`) sets no
`MEMINI_NAMESPACE`. It sets `MEMINI_NAMESPACE_PREFIX` to `personal`, `MEMINI_HOME` to
`personal/exikle` and `MEMINI_BASE_URL` to `https://memini.dcunha.io`.

After you change a pin, reconnect the memini MCP server (`/mcp`, then reconnect).
`/reload-plugins` does not reconnect it. The MCP `headersHelper` runs only when the server
connects. Until it reconnects, the hooks and the MCP tools point at different namespaces. Memory
then works only in part, and nothing reports an error.

### How the cascade actually flows

| Direction             | What crosses                                              |
| --------------------- | --------------------------------------------------------- |
| child → parent (up)   | durable tiers, read-only, always on under `scope: "full"` |
| parent → child (down) | only via a per-call `scope: "everywhere"`                 |
| sibling → sibling     | nothing, which is why the explicit link still exists      |
| any write             | stays put unless `visibility:` names an ancestor          |

`homelab/home-infra` keeps explicit links to sibling repos. The shared parent does not replace
any of them, because siblings inherit nothing from each other. To list the links, use
`GET /v1/links` (`X-Memini-Namespace: homelab/home-infra`). A namespace move repoints a link to
that namespace. A re-pin does not. So after you move a repo to a new namespace, make its link
again.

Until 2026-11-16, Frostlink had its own namespace and a tier-restricted link. Its 120 memories
(119 plus 1 superseded) moved into `homelab/home-infra` with `POST /v1/namespaces/move`. That
call merges into an existing namespace and keeps the ids. The move repointed the two frostlink
pins. It also left a link from `homelab/home-infra` to itself, and the team deleted that link.
The memories of both clusters now share one namespace, so their episodic memories show up
together. If a memory is true of one cluster only, name the cluster in its text.

### Write routing — the rule

The default project visibility is correct for almost everything. Use `visibility: "homelab"`
only when the fact is true of both clusters, and you otherwise have to learn it twice.

| Fact                                                                | Goes to              |
| ------------------------------------------------------------------- | -------------------- |
| `miroir` replica settings, `apply-ks` suspend behaviour             | `homelab/home-infra` |
| openebs-zfs restore mechanics, the towonel edge                     | `homelab/home-infra` |
| Canonical Forgejo remote is `Exikle` with a capital E               | `homelab`            |
| "No Comments in Manifests" applies on both clusters                 | `homelab`            |
| The clusters differ. Artemis uses `miroir`, Frostlink `openebs-zfs` | `homelab`            |
| "prefers to confirm before merging to main"                         | `personal/exikle`    |

Use this test. If the sentence names the hardware or the storage layer of one cluster, it is
project-level. If it names a convention, a workflow, or a difference between the two clusters, it
goes to `homelab`.

### History and checks

- MCP connects can send no namespace. Claude Code runs the MCP `headersHelper` with the cwd set
  to the plugin root, so the plugin cannot find the project. Every MCP call then goes to the
  server default `homelab` (`MEMINI_DEFAULT_NAMESPACE`). The dotfiles wrapper
  `home/claude/scripts/memini-headers.sh` corrects this: it walks the ancestors to the first cwd
  outside the plugin cache and exports it as `CLAUDE_PROJECT_DIR`
  ([#2756](https://git.dcunha.io/Exikle/home-infra/issues/2756), closed).

    Make sure of the scope. Do not assume it. A recall hit with `namespace` `homelab` and no
    `from` field means that the MCP side resolved to `homelab` itself. The fallthrough is then
    back. The connect log `~/.cache/claude-cli-nodejs/<project>/mcp-logs-plugin-memini-memini/*.jsonl`
    must say "retrieved 3 headers". If it says 2, the client sent no namespace.

- A namespace with the name of a folder basename is the sign of a cwd probe that resolved to the
  wrong place ([#2757](https://git.dcunha.io/Exikle/home-infra/issues/2757), closed). Before you
  assume that the memories of a project are gone, read `GET /v1/namespaces`.

- The deployment sets `homelab/hermes`, not a pin. The hermes HelmRelease sets
  `MEMINI_NAMESPACE: homelab/hermes` (`kube/clusters/artemis/apps/cortex/hermes/app/helmrelease.yaml`).
  On 2026-10-20 the team moved it from a top-level `hermes`, so the agent reads the shared
  `homelab` facts. Its own writes stay in `homelab/hermes`. Only a `visibility: "homelab"` write
  reaches the parent that your sessions read.
- Promotion to `homelab` happens one fact at a time. The team promoted three seed facts by hand.
  The rest arrive when you write new cross-cluster lessons with `visibility: "homelab"`. A bulk
  curation pass is not necessary, and memini has no bulk move by filter.
