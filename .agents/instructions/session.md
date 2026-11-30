# Session Notes — home-infra

The journal format and the memini rules are global (`~/.agents/AGENTS.md` § Memory). This file
holds only what is specific to this repo.

- (Claude Code) The journal hooks are global (`~/.claude/settings.json`). A `PreCompact` hook
  trims the log to its newest 250 lines and keeps one `.bak`, so do not prune it by hand.
- Record what you applied live with `test-ks` or `apply-ks` and on which cluster, what the user
  confirmed, and anything left suspended.
- For a Frostlink Talos or Kubernetes upgrade, record the outage window and whether the node came
  back clean. There is no second node to compare against next time.
- memini gets operational discoveries that cost real time to work out again: a quirk, a failure
  mode, a workaround. `.agents/` gets conventions, architecture and policy. If an agent must read
  a fact before it starts work, put it in a version-controlled instruction, reference or skill
  file, not in memory.
