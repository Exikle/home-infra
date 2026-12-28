# CLIProxyAPI subscription access

`kube/clusters/artemis/apps/cortex/cliproxyapi` runs CLIProxyAPI. It serves the Claude and Codex
subscriptions through their model APIs. See the [upstream project](https://github.com/router-for-me/CLIProxyAPI).

## What uses it

Agentgateway is the only client of the CLIProxyAPI Service. Apps send model requests to
agentgateway. Kritika's `claude` provider sends review and confidence requests to
`cliproxy/claude-haiku-5-5`. It reads `KEY_PR_REVIEW` from the `agentgateway` 1Password item.

Agentgateway serves these subscription models through its `/v1` route.

- `cliproxy/claude-haiku-5-5` uses the Anthropic API.
- `cliproxy/claude-opus-5-6` uses the Anthropic API.
- `cliproxy/claude-sonnet-5-6` uses the Anthropic API.
- `cliproxy/gpt-6.2-sol` uses the OpenAI API and needs a Codex login.
- `cliproxy/gpt-6.3-astra` uses the OpenAI API and needs a Codex login.

The gateway denies memini access to these routes to save subscription quota for app requests.
`cliproxy/gpt-6.2-sol` is a temporary exception (2026-12-27), because the OpenCode Go monthly quota
ran out. It resets on 2027-01-06. Undo steps, in order:
[#4090](https://git.dcunha.io/Exikle/home-infra/issues/4090).

The gateway allows 100 million input and output tokens per user per hour across `/v1`.
It allows 30 minutes for response headers and 10 minutes between frames in the response body.

## Lanes

`agentgateway/models/agentgatewaymodel.yaml` adds four model names for jobs, not models: `lane/lead`
(plan and hand out work), `lane/build` (write code), `lane/review` (check the work) and
`lane/research` (look things up). Each one is a virtual model with an ordered list of real models.
A request to a lane goes to its first model that is working.

- Each real model in `resourceset.yaml` has a health rule: a 429 (limit hit) or a 5xx takes it
  out of use for 5 minutes, and longer each time it happens again.
- The retry rule in `agentgatewaypolicy.yaml` sends the failed request again, so it reaches the
  next model with no error to the client. The exception is when CLIProxyAPI itself is down: the
  client can get a 503 for each CLIProxyAPI model in the lane first.
- A live test on 2026-12-07 forced the first model to fail. The same request was answered by the
  backup, streamed and not streamed.
- A 400 (for example a prompt longer than the model's context) is not retried on the next
  model. Clients must stay under the lane's smallest model, so the `lane/*` limits in the
  dotfiles `opencode.jsonc` follow these windows (2026-12-09): Claude 1M, Kimi 927k, MiniMax
  690k, GLM 521k and GPT-6.2 Sol 500k. GPT-6.3 Astra is 272k through Codex.
  `lane/lead` and `lane/build` are capped lower, at 318k input. Over 500k, Sol returns a 400.
  Change a lane's order or models here and its limit there together. The Artemis worker has its own
  limits in `opencode.json` in `Exikle/t3-artemis`.
- `lane/lead-std` and `lane/build-std` are copies of `lane/lead` and `lane/build` that OpenCode still
  sends. `lane/hard` and `lane/sweep` are old names that OpenCode no longer offers. Delete each of the
  four after 14 days without a request. The gateway log field `agw.ai.original_model` shows the name
  that a client asked for. Count only `gateway=cortex/agentgateway`, because the `t3-artemis-models`
  gateway has its own four lanes, on the Claude and Codex subscriptions only.
- Chat Completions and Anthropic Messages requests work on every lane. A Responses API request
  (Codex) fails with 400 when a lane falls through to a Claude model.

For Opus, send `"reasoning_effort": "high"` in an OpenAI Chat Completions request to
`cliproxy/claude-opus-5-6`. The gateway translates the effort for the Anthropic API.
The gateway looks up the full `cliproxy/` name in `agentgateway/models/configmap.yaml`. Each Claude
model needs an entry there under that name with the `adaptive_thinking` tag. Without it, `high` and
`xhigh` reach Anthropic as `medium`, and `max` as `high`.
A live streaming request returned a signed thinking event on this model ID.

## Configuration

The gateway and CLIProxyAPI ExternalSecrets read `CLIPROXYAPI_API_KEY` from the `cliproxyapi`
1Password item. CLIProxyAPI accepts that key from agentgateway. Its control panel is off. Its
management API is on, and agentgateway sends `/v8/management` to it, but only for the `ops` key
(the HTTPRoute and AgentgatewayPolicy in `agentgateway/models/management.yaml`).
T3 Code still calls `/v0/management`, so the same HTTPRoute rewrites the three paths that T3 uses
to their `/v8/management` names. Remove those rules when T3 calls `/v8/management` itself.
A NetworkPolicy allows ingress on TCP 8317 from agentgateway pods in `cortex`.

CLIProxyAPI pauses Claude and Codex requests by model after a rate limit. Other models can
still serve requests. It sends a stream keepalive every 15 seconds and retries once before
the first byte. It allows 15 seconds for an upstream TLS handshake and 25 seconds for
active requests to finish during shutdown.

CLIProxyAPI saves the login as a JSON file under `/data/.cli-proxy-api` on its persistent volume.
It refreshes the access token in that file. The kopiur component backs up the volume
(`kopiur.md`).

To see the configured image tag, run
`rg 'eceasy/cli-proxy-api' -A1 kube/clusters/artemis/apps/cortex/cliproxyapi/app/helmrelease.yaml`.

## Add or renew a login

If the subscription login expires, run the login again. To add or renew Codex access, use
`--codex-login` in the same command.

1. Start the login in the running Artemis pod.

    ```bash
    kubectl exec --context artemis -it -n cortex statefulset/cliproxyapi -- /CLIProxyAPI/CLIProxyAPI --config /etc/cliproxyapi/config.yaml --no-browser --claude-login
    ```

2. Open the URL that the command prints.
3. Sign in with the account for that provider.
4. If the browser shows an error on localhost, copy the full URL from the address bar.
5. Paste the URL when the command asks for the callback URL.
6. Wait for the command to save the auth file and exit.
7. In `kubectl logs --context artemis -n cortex statefulset/cliproxyapi --tail=20`, look for
   `auth file changed (CREATE)` or `(WRITE)` for the provider.

The server watches the auth directory and loads new files as soon as they appear. If you log in
with a different account, the previous auth file stays in `/data/.cli-proxy-api`.
