# memini Recall and Write-Path Tuning

The manifest has no comments (see `yaml-conventions.md` § No Comments in Manifests), so the
reason for each value is here. The primary source is `docs/guides/tuning-recall.md` in the memini
marketplace checkout.

Find the cause before you tune. Always run `memini doctor` first. A namespace mismatch is the
most common cause of "memini forgot everything". In a mismatch, writes go to one namespace and
recall reads another. No ranking setting can correct a pointer problem. The read set for
`Exikle/home-infra` is the repo, its `Exikle` ancestor, `personal/exikle` (home), and two links
(`Exikle/containers`, `Exikle/fingerjoin`). `memory-config.md` § Namespace Topology wins on
the layout.

| Setting                                | Value          | Why                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| -------------------------------------- | -------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MEMINI_WRITE_EMBED_TIMEOUT`           | `20s`          | The unset default is 5s. The pod logged many `embed_timeout` write failures. Each one stored a memory with no vector, so semantic recall can never find it. Recall had 20s. The write path did not.                                                                                                                                                                                                                                          |
| `MEMINI_RERANK`, `MEMINI_RERANK_MODEL` | `gte-reranker` | Switched from `jina-reranker` on 2026-12-20 (#3949). In an offline bench (memini `cmd/bench`, LoCoMo x2 and codingagent_v1), jina-reranker-v1-tiny made recall@5 5-9 points worse than no rerank, and about 1 in 10 live reranks fell back. gte-reranker-modernbert-base Q4_K_M added 5.7 points at pool 12, 1.8 at pool 8. `jina-reranker` was removed the same day. To roll back, restore its Model and InferenceService from git history. |
| `MEMINI_RERANK_MAX_DOC_CHARS`          | `1200`         | The bench measured gte at 1200 chars. Most memories are shorter anyway: of 413 live recall results, p50 was 404 chars and p90 1172. The old 1800 was set for jina's batch limit (#2755).                                                                                                                                                                                                                                                     |
| `MEMINI_RERANK_POOL`                   | `8`            | The default `0` reranks only the results that already go to the caller. So the cross-encoder can never rescue a memory that fused retrieval put below the cut. That rescue is most of its purpose. gte runs on CPU only (3 cores, `--threads 3`). On talos-gpu-01 (Xeon E5-2620 v3), 10 real recalls of 12 docs took p50 8.2 s and max 14.4 s. The rule was pool 12 if max ≤ 10 s, 10 if ≤ 14 s, else 8. So 8.                               |
| `MEMINI_RERANK_MAX_BATCH_CHARS`        | `120000`       | The `6000` default splits a deep pool into many serial requests. Many serial requests go past the rerank timeout much more easily than one large body. The setting guards the HTTP payload, not the context. Each pair gets its own forward pass.                                                                                                                                                                                            |
| `MEMINI_RERANK_TIMEOUT`                | `20s`          | This gives room for the deeper pool. It must stay below the client ceiling (`request_timeout_ms`, 30000 at the last check). If not, a slow rerank makes the client hang up first, and recall returns nothing instead of falling back to composite order.                                                                                                                                                                                     |
| `MEMINI_DEMOTE_AFTER`                  | `0`            | This turns off demotion. Demotion exposed many low-confidence durable memories. The "never recalled" clause of the sweeper is almost always true here, because recall runs rarely against a large store.                                                                                                                                                                                                                                     |

`qwen3-embedding` runs with `--threads 4` and stays off the control-plane nodes. On 2026-12-26, with
2 threads on `talos-gpu-01`, 39% of embedding calls failed in 24 hours, nearly all on timeouts. On
`talos-w-01`, 4 threads gave about 56 tokens/s while busy, against 42 with 2. The control-plane nodes
reach about 85 with 2, but they have 4 CPUs each and run etcd, so do not move it there for speed.

### LLM budget — the model, the token cap, and the assessment sweep

These values came after the shared opencode.ai `zen/go` monthly quota ran out. memini was the
biggest LLM consumer in the cluster, and it used the least efficient model available.

| Setting                     | Value                     | Why                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| --------------------------- | ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MEMINI_LLM_BASE_URL`       | `https://ai.dcunha.io/v1` | memini v0.7.46 moved to openai-go v4. That SDK refuses to send an API key over plain HTTP to anything but loopback (`authenticated requests require HTTPS`). So every dedup, merge and assessment call failed against `http://agentgateway.cortex.svc.cluster.local:4000/v1`. This is an exception to `AGENTS.md` rule 5: the in-cluster agentgateway listener has no TLS, so memini goes through the internal gateway.                                                                                                 |
| `MEMINI_LLM_MODEL`          | `opencode-go/minimax-m3`  | It was `opencode-go/deepseek-v4-flash`. A 2026-08-16 bake-off measured deepseek at 7,934 completion tokens / 35.9s on a task. minimax-m3 answered the same task correctly in 129 tokens / 1.9s. That is about 60x the cost for no gain in accuracy. The team applied that result to hermes and missed it here.                                                                                                                                                                                                          |
| `MEMINI_LLM_MAX_TOKENS`     | `8192`                    | This value came with the model change, not after it. The value `0` keeps the built-in 4096 budget of the client, and hidden reasoning tokens use that budget. minimax-m3 is `supportsReasoning: true`. So a used-up budget returns `finish_reason: length`, and the whole pipeline call is silently lost.                                                                                                                                                                                                               |
| `MEMINI_ASSESS_INTERVAL`    | `6h`                      | The default is `1h`. The importance-backfill sweep causes most of the calls. Each hourly run assesses `ASSESS_MAX_PER_RUN` rows in batches of `ASSESS_BATCH`. That is up to ten LLM calls an hour, in addition to dedup. The sweep drains a backlog. So a longer interval makes the drain slower, but it removes no capability.                                                                                                                                                                                         |
| `MEMINI_ASSESS_MAX_PER_RUN` | `100`                     | The default is `200`. This halves the ceiling per run, for the same reason.                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `MEMINI_ASSESS_BATCH`       | `10`                      | The default is `20`. Set on 2026-09-06. `minimax-m3` returns a well-formed `{"scores":[…]}` array that is one or two entries short of a 20-item batch. memini treats a positional length mismatch as a lost batch. A failure in the first batch stops the whole pass, so at batch 20 the sweep wrote nothing. This is not truncation. `finish_reason: stop` came at about 100 completion tokens against an 8192 cap, so a higher `MEMINI_LLM_MAX_TOKENS` does nothing here. At batch 10, the same 100 rows assessed 90. |
| `MEMINI_CHUNK_EMBED`        | `true`                    | This only adds to recall. memini also embeds long memories in overlapping segments. So recall can find a match after `EMBED_MAX_ITEM_CHARS`, not only in the prefix. It runs on the local `qwen3-embedding`, so it uses no upstream quota. The `BACKFILL_INTERVAL` loop builds the segments, not the write path.                                                                                                                                                                                                        |

The cap is a ceiling, not a reservation. A higher `MEMINI_LLM_MAX_TOKENS` does not increase the
spend on calls that give a short answer. It only stops a long answer from being cut off into a
lost call. Truncation is the more expensive failure. The tokens are spent in both cases, and
truncation discards the result.

Do not "fix" a quota outage with a model that has a smaller-sounding name. One opencode.ai
workspace serves all the `opencode-go/*` models on one monthly quota. So there is no cheaper tier to
drop to there. `minimax-m3` is already the low-cost option. `deepseek-v4-flash` is the expensive
one, with a name that sounds fast.

A long outage loses work. memini v0.7.49 tries a consolidation job 20 times over a little more than
3 hours, then marks it dead and never runs it again. The memory itself stays, but not merged.

**Temporary, 2026-12-27:** the Go monthly quota ran out, so memini uses `cliproxy/gpt-6.2-sol` with
`MEMINI_LLM_EXTRA_BODY` set to low reasoning effort. Undo it after the reset on 2027-01-06, in the
order in [#4090](https://git.dcunha.io/Exikle/home-infra/issues/4090). Do not use
`cliproxy/claude-haiku-5-5`: it returns a 400 for the `json_object` response format that memini
sends.

### Known-remaining items

- `memini reembed` rewrites the whole store when you change the embedding model. It does not fill
  gaps. Run it only after a change of the embedding model.
- `MEMINI_RERANK_MIN_SCORE` is `1.6` for gte-reranker (2026-12-20,
  [#2753](https://git.dcunha.io/Exikle/home-infra/issues/2753)). It drops every rerank candidate
  that scores below it. With it set, a rerank that fails or times out returns no results instead
  of falling back to composite order, so a down reranker means empty recall. The value is specific
  to the model. Sweep again after any reranker change, never copy it: score (query, candidate)
  pairs against `/v1/rerank` directly, or use `go run ./cmd/bench -rerank-gate` from the memini
  repo. Recall responses never return the rerank score.
- `MEMINI_ASSESSED_SALIENCE_WEIGHT` is still `0`. The assessment sweep runs and costs money. But
  at weight 0, its score goes only to the rerank-pool reservation (`RECALL_IMPORTANCE_RESERVE`).
  The score decides which candidates the reranker sees. It never decides their order. To use
  what the sweep produces, raise the weight. But the weight also controls the lifecycle, not only
  the ranking. Salience controls short-term cap eviction, briefing order, and which memory
  survives dedup. The docs say to benchmark it first, so the team did not change it.
  [#2754](https://git.dcunha.io/Exikle/home-infra/issues/2754)
- The CPU of the reranker is the limit, not batch size. With gte on 3 cores, 12 docs of 1200
  chars each took 13.5-18.5 s and 25 docs took 34-38 s, against a 20s `MEMINI_RERANK_TIMEOUT`.
  Do not raise `MAX_DOC_CHARS` or `RERANK_POOL` before you time a pool by hand: POST real recall
  results to `/v1/rerank` through a port-forward, one request at a time.
- gte scores separate well: real home-infra queries top out at about 2.5-3.9, and off-topic
  queries at 0.9 or less. In the LoCoMo gate sweep, 1.6 kept all recall and let 0% of
  foreign-namespace results through; 1.4-1.5 let 3-6% through, and 1.7 started to lose recall
  (#3949).

### The client side is the bigger lever on "memory feels unused"

During the memini tuning, recall events were much rarer than `remember` events, and there were no
`answer` events. Saving is not the problem. Agents almost never call recall. The settings that
matter are client behaviour defaults: `recall_limit`, `inject_recall_min_score`,
`inject_pretool_min_score`, `inject_briefing_facts`. The server serves them in the
`POST /v1/handshake` response. To read the live values, use `GET /v1/settings/defaults`. It is
safe and writes nothing. At tuning time, a 0.5 floor cut close to the median composite score.
Raise one setting at a time and watch the `inject` activity events. If you change all four
together, you flood the context and get the opposite complaint.

The HelmRelease sets `MEMINI_CLIENT_DEFAULTS`, so the environment owns this layer
(`managed_by: env`). `PUT /v1/settings/defaults` then returns 409. To change a default, add its
key to the `MEMINI_CLIENT_DEFAULTS` JSON. A key that is not in the JSON keeps the built-in value.

A client env var wins over the served default. The plugin resolves each setting in this order:
env, then server, then built-in (`effectiveSetting()` in the generated client script of the
plugin). No client sets a score floor now, so the served 0.5 applies everywhere.
`request_timeout_ms` (served `30000`) is the ceiling. `MEMINI_RERANK_TIMEOUT` must stay below
it.

`MEMINI_RECALL_BUDGET_MS` (and the opencode plugin option `recall_budget_ms`) is how long a hook
waits for the per-prompt recall before the turn goes on without it. It is client-only; the server
cannot serve it. The default is 2000. Warm searches took 1.5 to 2.2 s here, so most per-prompt
recalls were thrown away. The dotfiles set 5000 for Claude Code and OpenCode. A
cold search (about 13 s) still misses, and that is fine. In Claude Code the same budget also caps
the PreToolUse recall on file reads and edits.
