# Cortex MCP Fleet — per-server reference

This file holds everything that the `cortex` MCP manifests used to say in comments. Manifests
under `kube/clusters/artemis/apps/cortex/` carry no prose (`yaml-conventions.md`
§ No Comments in Manifests). The reasons live here.

agentgateway replaced LiteLLM on 2026-10-26. The gateway also serves model traffic. This file
covers the MCP routes. The [CLIProxyAPI reference](cliproxyapi.md) lists the subscription model routes.

## Layout

| Piece                | Where                                                                              |
| -------------------- | ---------------------------------------------------------------------------------- |
| Controller + CRDs    | `kube/clusters/artemis/apps/agentgateway-system/agentgateway/{crds,app}`           |
| Gateway, models, MCP | `kube/clusters/artemis/apps/cortex/agentgateway/{gateway,models,mcp}`              |
| MCP server workloads | `kube/clusters/artemis/apps/cortex/mcp/app/<member>` (Kustomization `mcp-servers`) |

The controller has its own `agentgateway-system` namespace, because it is an operator for the
whole cluster (`cluster-conventions.md` § App Directory Structure). The gateway and the workloads
are in `cortex`. `ls kube/clusters/artemis/apps/cortex/mcp/app/` lists the fleet. The shape is the
"fleet" shape in `app-structure.md`. HelmRelease and Service names are `mcp-<name>`. The one
exception is `victoria-logs-mcp`.

## The shape of the thing

One server is one backend and one path. Each MCP server has its own `AgentgatewayBackend`
(`mcp-<name>`) with one target, and its own `HTTPRoute` (`mcp-<name>`) that maps `/mcp/<name>` to
it. A backend never holds two servers. A client registers each server that it wants, so the client
decides which tools it loads.

| Key (field on the `agentgateway` 1Password item) | Servers                                                                                 |
| ------------------------------------------------ | --------------------------------------------------------------------------------------- |
| `ops` (`KEY_OPS`)                                | flux, forgejo, github, ha, k8s, unifi                                                   |
| `general` (`KEY_GENERAL`)                        | arr, context7, grafana, kubesearch, searxng, seerr, sparkyfitness, trawl, victoria-logs |

A Flux Operator `ResourceSet` makes these objects. Each server is one
`ResourceSetInputProvider` (`mcp-<name>`) with the label `mcp.dcunha.io/server: "true"`. Its
`defaultValues` hold `name`, `host`, `port` and `key`, and for some servers `secret`,
`secretKey` (the upstream token) and `sni`. The ResourceSet `agentgateway-mcp`
(`agentgateway/mcp/resourceset.yaml`) selects every provider with that label. For each one, it
makes the backend, the route and a key policy (`mcp-<name>-key`). If you remove a provider, Flux
deletes its three objects.

The provider of a server with a workload in `cortex` sits next to that workload, in
`mcp/app/<name>/resourcesetinputprovider.yaml`. context7, kubesearch, sparkyfitness and trawl
have no workload in `cortex`, so their providers are in
`agentgateway/mcp/resourcesetinputprovider.yaml`. To render the objects offline, give
`flux-operator build resourceset` the ResourceSet and all provider files
(`--inputs-from-provider`).

`agentgateway/mcp/agentgatewaypolicy.yaml` holds the policies that the template does not make:
the shared policy, and the tool rules of the two servers that have them (`mcp-forgejo-tools`,
`mcp-arr-tools`). Each tool rule targets the backend of its server.

The shared policy `agentgateway-mcp-backends` selects every backend with the label
`app.kubernetes.io/component: mcp`. It sets the 300 s upstream timeout and removes `x-api-key`. A
new backend with that label gets both. Without the timeout, a call that takes more than 10 s fails
with `upstream call timeout` (the default of the gateway). The ha server builds its search index
on the first call after a restart, so that call is slow.

The key policy of each server allows only the key in its `key` input. The `apiKey.user_id` must be
equal to the key name, and the request must have no
`Authorization` header. The gateway-wide policy `agentgateway-auth` (Strict) checks that the key
is valid. A key on a path of the other key gets `403`.

Each backend sets `sessionRouting: Stateless` (§ Upstream sessions). Each backend leaves
`failureMode` and `prefixMode` at their defaults. With one target, `FailOpen` changes nothing,
and the default `Conditional` prefix adds no prefix.

### Clients must send the key as `x-api-key`

agentgateway forwards client headers to the MCP server. For that reason, the shared policy removes
`x-api-key` before it forwards the request. It cannot do the same for `Authorization`. If it
removed that header, it also removes the upstream token of each target. forgejo, github, unifi,
context7 and sparkyfitness get their tokens through `policies.auth.secretRef`. So the key
policies refuse `Authorization` instead. If a client sends `Authorization: Bearer <key>` to an MCP
path, the gateway refuses the request.

The models route has the matching rule. The gateway reads the key through a CEL expression, and
that expression removes no header. So the `agentgateway-models` policy removes `x-api-key` before
the request goes upstream. Without that policy, a client that sends `x-api-key` to an
OpenAI-format model gives its gateway key to opencode.ai. Anthropic-format models overwrite the
header themselves.

### Tool names

The gateway passes each tool name through without a prefix. The client adds the name of its
registration. Claude Code shows `mcp__<server>__<tool>`, for example `mcp__victoria-logs__query`.
OpenCode shows `<server>_<tool>`, for example `victoria-logs_query`.

Server names are a fixed public interface. If you rename a server or its path, you break every
skill, runbook, permission rule and habit that names one of its tools, and nothing tells you. Do
not rename a server to make it tidy.

Two older forms are out of date. The tier form (until 2026-12-07) was
`mcp__<tier>__<target>_<tool>`, for example `mcp__observe__victoria-logs_query`. The LiteLLM form
was `mcp__litellm-<tier>__<alias>-<tool>`.

### Upstream sessions: `sessionRouting: Stateless`

Every backend sets `spec.mcp.sessionRouting: Stateless`. With this value, the gateway opens a new
session on each target for each request. It sends `DELETE` when the response is complete (v1.6.0
`serve_stateless`). The default is `Stateful`. Under `Stateful`, the 30-minute idle reaper of the
gateway removes only its own entry and sends nothing upstream. So every stateful server keeps every
session that it ever got, and its memory grows without limit. The CRD has no field for a session
time limit. The cost of
`Stateless` is one more upstream round trip for each call. A client `GET` or `DELETE` gets `405`,
and the MCP spec permits that.

### One replica, on purpose

`agentgatewayparameters.yaml` sets one replica. The models route has no token rate limit since
2026-12-11: it froze agents for up to 23 minutes. Each plan's own limit and the lane failover
handle limits instead.

### The forgejo allow-list

forgejo registers a few hundred tools, with `FORGEJO_DISABLED_AREAS` set to turn off
actions, organizations, packages and repo-settings. To see the tag, run
`grep tag: kube/clusters/artemis/apps/cortex/mcp/app/forgejo/helmrelease.yaml`. The
Deny rule in the policy `mcp-forgejo-tools` (`agentgatewaypolicy.yaml`) permits 37 of them. The 37 tools keep the issue tracker, Renovate PR triage and code reads. The rule removes
these tools:

- All `admin_*` tools.
- Org, team and user management, notifications, templates and social endpoints.
- The file create, update and delete calls. These calls make commits that the instance key
  signs. That goes around the two-identity signing model in `commit-style.md`.

The list keeps `merge_pull_request` and `update_pr_branch`. Both also make server-side commits that
the instance key signs. That fits the signing model only for Renovate PRs, which are
instance-signed by design. Never use them on your own work (`commit-style.md` § Two-identity
signing model wins).

The rule filters `tools/list` and applies when a client calls a tool. A connected client can
keep a cached list. To make sure that the filter works, start a new session and list its tools.

## Adding an MCP server

1. If the server needs a workload, add a member under
   `kube/clusters/artemis/apps/cortex/mcp/app/<name>/`. Copy a sibling, and list it in
   `mcp/app/kustomization.yaml`. Name the Service `mcp-<name>`.
2. Add a `ResourceSetInputProvider` named `mcp-<name>`. Copy a sibling, and keep the label
   `mcp.dcunha.io/server: "true"`. If the server has a workload in `cortex`, put the provider in
   `mcp/app/<name>/resourcesetinputprovider.yaml` and list it in that folder's
   `kustomization.yaml`. If it has none, add it to
   `agentgateway/mcp/resourcesetinputprovider.yaml`. The `name` input becomes the public path and
   the client registration name. Choose it one time.
3. Set `key` to `ops` or `general`.
4. If the server needs an upstream token, set `secret` and `secretKey` to the Secret that holds it.
   Make that Secret with an ExternalSecret in the HelmRelease of the workload, or in
   `agentgateway/mcp/externalsecret.yaml`. Never depend on the client to send the token.
5. If the server needs tool rules, add a policy `mcp-<name>-tools` that targets its backend in
   `agentgateway/mcp/agentgatewaypolicy.yaml`.
6. If a client needs its own key, store it in the item of that client. Then add a labelled
   Secret in `gateway/externalsecret.yaml` with an explicit `remoteRef.property`. The `opencode`
   item and its `AGENTGATEWAY_API_KEY` field are an example.
7. Add the server to each registration file in `memory-config.md` that must load it.
8. Run `test-ks` for `mcp-servers` and `agentgateway-mcp`. Then test with a real client, and count
   the tools.

From the workstation, clients reach a server at `https://ai.dcunha.io/mcp/<name>`. In the
cluster, they reach it at `http://agentgateway.cortex.svc.cluster.local:4000/mcp/<name>`.

## Per-server notes

### Paseo (`cortex/paseo`)

Paseo runs OpenCode in `cortex/paseo` on Artemis. Open `https://paseo.dcunha.io` to reach it.
At startup, Paseo fetches `dotfiles` and fast-forwards a clean `main` that tracks `origin/main`.
Other branches and local edits stay in place. Paseo applies the pod dotfiles and installs their
pinned tools. Then it fetches the other repositories, fast-forwards clean default branches and
installs Git hooks.

Git uses `Exikle` over HTTPS through `edge-gateway`, and signs commits as
`Dixon D'Cunha <Exikle@users.noreply.github.com>`. `fjo` uses `day-bot`, so issues, comments and
PRs made from Paseo show as day-bot (#3843). Git stays on Exikle because home-infra and frostlink
let only Exikle push to `main`. The credentials stay in memory. Init reads `FORGEJO_TOKEN` (git),
`DAY_BOT_FJO_TOKEN` (`fjo`) and `GIT_SIGNING_KEY` from the `paseo` item in the Artemis 1Password
vault, and seeds the `fjo` host entry.

The `paseo` Kubernetes account has `cluster-admin`. The `paseo-talos` account has `os:admin`.
Cilium permits the Talos API on TCP 50000 for all current and future Artemis nodes. Run
`test-ks` from the workstation and follow the production rules in [AGENTS.md](../../AGENTS.md).

To rotate the `paseo-artemis` token, create a replacement on the `Exikle` account. Give it
`write:repository` and `write:issue`. Replace `FORGEJO_TOKEN` in the `paseo` item. To rotate the
`fjo` token, make a new day-bot token and replace `DAY_BOT_FJO_TOKEN` the same way.
Wait for the ExternalSecret `paseo-git` to sync and for Reloader to replace the pod.
In the new pod, run `fjo pr list -R Exikle/home-infra` and `git ls-remote origin HEAD`
from `/workspace/home-infra`. If both commands succeed, revoke the old token in Forgejo.

### arr (`mcp-arr`, target `arr`, general)

<https://github.com/aplaceforallmystuff/mcp-arr>. It runs the official GHCR image, not npx. The
project publishes to npm by hand, and npm lags far behind the tags.

The seven `trash_*` TRaSH-guide helpers have no upstream switch to turn them off.
The policy `mcp-arr-tools` denies them. Health is `GET /health`.

Claude rejects the top-level `anyOf` in two tools. A response rule in `mcp-arr-tools`
rewrites the schemas for `radarr_get_manual_import_candidates` and `radarr_manual_import`. Their input descriptions tell the caller to provide `folder` or
`downloadId`. The arr server still enforces that requirement.

On 2026-10-26, the team examined one server to replace both arr and Seerr. `bardesss/arr-mcp` is
the only usable candidate, and it needs its own configuration volume and UI. The team kept two
servers.

### context7 (target `context7`, general)

It is a hosted endpoint at <https://mcp.context7.com/mcp>. It has no container and no workload,
so there is nothing to harden. The gateway sends the key as the upstream token of the target, with
an explicit TLS `sni`. It has 2 tools.

### kubesearch (target `kubesearch`, general)

It is a hosted endpoint at <https://beta.kubesearch.dev/mcp>. The developer of kubesearch.dev
runs it over the same crawl index. It needs no key, so the target has only the TLS `sni`. It has
11 tools. If the server moves off the `beta.` host, change `host` and `sni`.

### trawl (target `trawl`, general)

The app itself serves MCP at `/mcp` on its own port 8191, in `media`. It has no MCP workload in
`cortex`. Trawl turns the route on only when `MCP_ENABLED` is `"true"`, so the HelmRelease sets
it. MCP in trawl has no authentication. Upstream says that you must keep it on a private
network. Do not give trawl a public route. The `general` gateway key is the only gate.

### forgejo (`mcp-forgejo`, target `forgejo`, ops)

<https://code.squarecows.com/SquareCows/forgejo-mcp>, package `@ric_/forgejo-mcp`. The image is
ours, `git.dcunha.io/exikle/forgejo-mcp`. `Exikle/containers` (`apps/forgejo-mcp`) builds it from
the npm release, and it runs upstream `dist/http.js`. Renovate bumps the npm version there.

Do not wrap `dist/http.js` again. Upstream keeps one transport for each session, with an LRU
limit. A local wrapper once had no limit and leaked memory.

We override two upstream defaults, `PORT` and `RATE_LIMIT_MAX`. `PORT` defaults to 3000. The
upstream default for `RATE_LIMIT_MAX` is 100 requests a minute for each client IP. Every request
comes from the one IP of the gateway. Under stateless routing, each tool call makes four requests.
So we set the limit to 6000. Health is `GET /health`.

The server acts on Forgejo as `day-bot` (`FORGEJO_TOKEN` ← `DAY_BOT_MCP_TOKEN` in the `forgejo`
item). To check it, call `get_authenticated_user`.

### flux (`mcp-flux`, target `flux`, ops)

<https://github.com/controlplaneio-fluxcd/flux-operator>. It comes from the same vendor as the Flux
Operator that this cluster already runs. Keep the two versions in step. Compare
`grep -n 'repository\|tag' kube/clusters/artemis/apps/cortex/mcp/app/flux/helmrelease.yaml` with
the image of the `flux-operator` Deployment.

It runs `serve --transport http --port 8080 --read-only --mask-secrets`. `--mask-secrets` defaults
to true. We pass it explicitly, so the intent stays if the upstream default changes.

`--read-only` leaves 10 tools, not the 15 that upstream documents:
`get_flux_instance`, `get_kubernetes_api_versions`, `get_kubernetes_events`,
`get_kubernetes_logs`, `get_kubernetes_metrics`, `get_kubernetes_resources`, `read_flux_doc`,
`search_flux_docs`, `trace_kubernetes_resource` and `diff_kubernetes_manifest`. The flag turns off
the five tools that change the cluster: `reconcile_flux_resource`, `suspend_flux_reconciliation`,
`resume_flux_reconciliation`, `apply_kubernetes_manifest` and `delete_kubernetes_resource`. That
is the purpose of the flag, because `AGENTS.md` rule 2 forbids exactly those actions through MCP.
`diff_kubernetes_manifest` stays in read-only mode. It reads and compares. It does not apply.

It uses its own ServiceAccount `mcp-flux-sa` (`flux/rbac.yaml`), bound to the existing `mcp-k8s`
ClusterRole. It does not use the default ResourceSet of the chart, which grants `cluster-admin`.
The image is distroless and runs as uid 65532, not 1000. For that reason, its
`podSecurityContext` is different from most of the fleet.

It overlaps `k8s` on generic resource reads. The team accepted that, because nothing else provides
`search_flux_docs` and `get_flux_instance`. It has no health route, so its probes are TCP.

### github (`mcp-github`, target `github`, ops)

<https://github.com/github/github-mcp-server>, official. The `http` subcommand serves Streamable
HTTP at the server root (`/`), not at `/mcp`. That is the reason for `path: ""`. The team
confirmed this against `docs/streamable-http.md` and the hosted `api.githubcopilot.com/mcp/`
convention.

`GITHUB_READ_ONLY=true` is set. This repo mirrors to GitHub, and an agent never writes there.

In `http` mode, the server takes the token only from the `Authorization` header of the request.
The gateway adds that header. Only `stdio` mode reads `GITHUB_PERSONAL_ACCESS_TOKEN`. So the pod
mounts no token. The ExternalSecret stays, because the gateway's `secretRef` reads `github-mcp`.
It has no health route. `/` returns 401, so the probes use the static
`/.well-known/oauth-protected-resource`.

### grafana (`mcp-grafana`, target `grafana`, general)

<https://github.com/grafana/mcp-grafana>, official. The default transport is stdio, so it needs an
explicit `-t streamable-http`.

`-allowed-hosts` is required. It must include the service FQDN without a port. Its default is the
loopback variants of `--address`. agentgateway sends the target host without a port as the `Host`
header, so `mcp-grafana.cortex.svc.cluster.local` must be in the list. If it is not, the server
refuses every request with `403 Forbidden` before the request gets to the MCP handler. At the
same time, the pod stays `1/1` Running and the backend reports healthy. The same check guards
`/healthz`. The kubelet sends the pod IP as `Host`, so the probes carry `Host: mcp-grafana:8000`.

We set `-disable-write`, and `-disable-*` for Asserts, Incident, OnCall and Pyroscope. These are
the only groups in the default `-enabled-tools` list that this cluster does not run. Athena,
ClickHouse, CloudWatch, Elasticsearch, Graphite, InfluxDB, Quickwit, Snowflake, Assistant and
Agent o11y are off by default. Their flags did nothing, so the team removed them.

Make its `GRAFANA_SERVICE_ACCOUNT_TOKEN` in Grafana, under Administration → Service Accounts →
Add service account token.

### ha (`mcp-ha`, target `ha`, ops)

The image is ours, `git.dcunha.io/exikle/home-assistant-mcp`. It uses the `ha-mcp-web` command
and the environment names of upstream <https://github.com/homeassistant-ai/ha-mcp>. It serves
Streamable HTTP at `/mcp` on port 8086, and metrics on port 8081. The upstream `ha-mcp` image does
not run in the cluster.

`ENABLE_TOOL_SEARCH=true` replaces the full catalogue with search tools. On 0.3.0, the server lists
11 tools. The first request after a restart is slow, because the server builds its search index on
first use. The shared 300 s timeout (§ The shape of the thing) covers that call.

`HA_MCP_DISABLE_SETTINGS_UI=true` turns off the settings page, which has no authentication.
The probes use `/healthz` and `/readyz`. The server has no auth of its own, so the `ops` key on the
gateway is its only gate.

The server talks to the Home Assistant OS VM on hestia, through the Service
`home-assistant.external-endpoints.svc.cluster.local:8123`. Make its token on that Home Assistant,
under Profile → Long-Lived Access Tokens → Create Token. Store it as `ACCESS_TOKEN_HESTIA` on the
`home-assistant` 1Password item. The ExternalSecret maps that field to `HA_TOKEN` in the pod. The old
`HA_TOKEN` field belongs to the retired cluster Home Assistant.

### k8s (`mcp-k8s`, target `k8s`, ops)

<https://github.com/containers/kubernetes-mcp-server>. Auth is the in-cluster ServiceAccount
`mcp-k8s-sa`. The server finds it automatically at runtime. `--port` starts Streamable HTTP at
`/mcp` and SSE at `/sse` together. It and `flux` are the only two members with
`automountServiceAccountToken: true`. They are the only members that need an identity on the API
server.

The RBAC has no `secrets` rule. In the Kubernetes API, `list` returns full objects, `.data`
included. So a `secrets: list` grant gives full read access to every credential, from an LLM tool
endpoint. There is also no `patch` on `helmreleases`, `kustomizations` or workloads (`AGENTS.md`
rule 2: no cluster changes through MCP). The live rule set is
`kubectl get clusterrole mcp-k8s --context artemis -o yaml`. `hermes.md` § RBAC summarises it.

We keep these writes on purpose, as operational actions and not configuration changes:
`pods/exec: create`, `pods: delete`, `jobs: delete`, `events: create` and `*/scale`. Read-only
access to `fluxcd.controlplane.io` lets the ops key look into its own control plane.

`disable_destructive = true` (in `resources/config.toml`) enforces the rule "never apply cluster
changes through MCP" in the server itself. It also removes `pods_exec` and `resources_scale`,
which carry `destructiveHint=true`. So the exec and scale grants above are not in use today. To
get them back, replace `disable_destructive` with an explicit `disabled_tools` list.
`disabled_tools` also removes four tools that cannot work here:

- `pods_run`, because there is no `pods: create`.
- `nodes_log` and `nodes_stats_summary`, because there is no `nodes/proxy`.
- `projects_list`, because it is for OpenShift.

`denied_resources` blocks Secret as a second wall behind RBAC. It has 10 tools. Health is
`GET /healthz`.

### searxng (`mcp-searxng`, target `searxng`, general)

<https://github.com/ihor-sokoliuk/mcp-searxng>. `MCP_HTTP_HOST` must be `0.0.0.0`. Its default is
127.0.0.1 only, and the gateway pod cannot reach that address. It has 4 tools. The in-cluster
`searxng` app backs it, not a public instance. Health is `GET /health`.

### seerr (`mcp-seerr`, target `seerr`, general)

<https://git.dcunha.io/Exikle/seerr-mcp>, a Go rewrite of upstream overseerr-mcp v2.3.1 on the
official go-sdk. The image is ours, `git.dcunha.io/exikle/seerr-mcp`. It speaks MCP 2026-07-28 and
the legacy protocol versions. It is stateless over HTTP (no sessions).

`ALLOWED_ORIGINS` is `*`. The gateway forwards the `Origin` header of the client, and the
gateway's CORS SecurityPolicy does the origin check.

The env var is `SEERR_URL`, not `SEERR_HOST`. If you set the wrong one, the server breaks with no
message.

It has 8 tools. Six are ported from upstream. The other two are `seerr_find_api` and
`seerr_call`. `seerr_find_api` gives areas, browse, search and details over all of the Seerr
API. `seerr_call` runs any operation. `seerr_call` masks secrets in replies. On a write, it
puts a secret back only into the same key in the same settings area. It refuses the key-rotating
`POST /settings/main/regenerate`, `POST /settings/initialize` and `/auth/*`. Health is
`GET /health`. The app and its tools are `seerr`, not "Jellyseerr". See `media-stack.md`.

### sparkyfitness (target `sparkyfitness`, general)

It has no workload. SparkyFitness serves MCP in its own process at `POST /mcp` on its server
Service. So the target points at `sparkyfitness-server.default.svc.cluster.local:3010`.

Auth is an API key for each user. Make it in the app, under Settings → Developer & Integrations →
API Key Management (`/settings?section=api-settings`). It is stored as `MCP_API_KEY` on the
`sparkyfitness` 1Password item. Postgres RLS limits every tool to the user of that key.
`API_ENCRYPTION_KEY` on the same item is the server's key for encryption at rest, not a bearer
token. If you send it as a token, the server returns 401.

### unifi (`mcp-unifi`, target `unifi`, ops)

<https://github.com/sirkirby/unifi-network-mcp>, the Network server of the UniFi MCP monorepo.
It talks to the UniFi console at `10.10.99.1`. In a container, the server runs as PID 1, so
`UNIFI_MCP_HTTP_ENABLED=true` gives Streamable HTTP at `/mcp` with no stdio. Port 3000 is the
default.

`UNIFI_MCP_HTTP_AUTH_TOKEN` makes the server refuse every request without
`Authorization: Bearer <token>`. The gateway sends it from the `unifi-mcp` Secret. The token is
`UNIFI_MCP_TOKEN` on the `unifi` 1Password item. A token that is set but empty stops the server
at startup. `UNIFI_MCP_ALLOWED_HOSTS` must hold the service FQDN, because the gateway sends it as
`Host`. The probes are TCP, because an HTTP probe gets a 401 without the token.

Auth to the console is `UNIFI_API_KEY` only, the same key that `unifi-dns` uses. With an API key
and no username and password, the server reads inventory (devices, clients, networks, WLANs,
firewall policies). Writes, historical clients, events and the event websocket need a local
console admin in `UNIFI_USERNAME` and `UNIFI_PASSWORD`. The log line
`Network event websocket unavailable without session credentials` is the expected result.

It has 210 tools, but the default lazy registration lists only 9: the meta-tools
(`unifi_tool_index`, `unifi_execute`, `unifi_batch` and others) and two read tools. Every other
tool runs through `unifi_execute`. Mutations use preview-then-confirm by default
(`UNIFI_TOOL_PERMISSION_MODE=confirm`).

### victoria-logs (`victoria-logs-mcp`, target `victoria-logs`, general)

<https://github.com/VictoriaMetrics/mcp-victorialogs>, official. It has 13 tools.

The workload is `victoria-logs-mcp`, while every sibling is `mcp-<x>`. The team kept this name on
purpose, because a rename means that the Deployment and the Service are made again. Do not rename
it to make it tidy.

The embedded bleve index is an in-memory keyword index over its docs, not a vector DB. Most of its
memory is that index. Before you change the 256Mi limit, run
`kubectl top pod -n cortex -l app.kubernetes.io/name=victoria-logs-mcp --context artemis`. Health
is `/health/liveness` and `/health/readiness`.

## Fleet-wide

### The CORS SecurityPolicy is load-bearing

`gateway/securitypolicy.yaml` exists for MCP clients that run in a browser (VS Code, web UIs). It
must continue to expose `Mcp-Session-Id`. A client uses that header to track a stateful
streamable-http session. If you remove it, only those clients break, with no message. Every
server-side caller continues to work.

### Security posture

Every member that runs a container has these settings:

- `runAsNonRoot`, with uid/gid 1000. `flux`, `ha` and `seerr` run as uid/gid 65532.
- `allowPrivilegeEscalation: false`.
- `capabilities: drop: [ALL]`.
- `readOnlyRootFilesystem: true`, with a `/tmp` emptyDir.
- `automountServiceAccountToken: false`. `k8s` and `flux` are the exceptions.

`grep -rn runAsUser kube/clusters/artemis/apps/cortex/mcp/app` shows the uid of each member.

Every member has liveness, readiness and startup probes (startup: 5 s period, 30 tries). The
section of each server above gives its paths.

### Tool-surface budget

Every tool schema costs tokens on every turn. That is the reason that the team counts tools. The
counts for each server above are the numbers to know. To measure a server, run this command from
a pod that has the key of the server. Use `x-api-key`, not `Authorization`:

```bash
curl -s -X POST "http://agentgateway.cortex.svc.cluster.local:4000/mcp/<name>" \
  -H "x-api-key: $KEY" -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}'
```

That command proves the handshake. A full `tools/list` needs the `Mcp-Session-Id` that the
`initialize` reply returns. If you need the byte count, use a real MCP client.
