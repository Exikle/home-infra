// GENERATED FILE — do not edit here.
// Source:     .claude/hooks/guard-rules.json
// Regenerate: python3 .claude/hooks/gen-guards.py
// Verified:   python3 .claude/hooks/gen-guards.py --check   (runs in pre-commit)
//
// opencode counterpart to .claude/hooks/guard-destructive.sh. Both are generated from
// the same rule table and run the same cases, so the two cannot drift apart.

const RULES = [
  {
    id: "kubectl-mutation",
    pattern: new RegExp("^(?:kubectl|kubecolor)(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+(?:apply|patch|replace|create|edit|scale|drain|set|label|annotate)\\b"),
    reason: "Direct kubectl writes bypass GitOps",
    alternative: "Apply through the apply-ks task of the cluster: 'mise run //kube/clusters/<cluster>:apply-ks <ns> <ks>'. cordon, uncordon and rollout are not blocked.",
  },
  {
    id: "kubectl-delete-critical",
    pattern: new RegExp("^(?:kubectl|kubecolor)(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+delete\\b(?=.*(?:\\s-[fkR]\\b|\\s--(?:all|filename|kustomize|recursive)(?=[\\s=]|$)|\\s(?:ns|namespaces?|pvcs?|pvs?|persistentvolumes?|persistentvolumeclaims?|nodes?|no|deploy|deployments?|ds|daemonsets?|sts|statefulsets?|secrets?|crds?|customresourcedefinitions?|clusters?|helmreleases?|hr|kustomizations?|ks|ocirepositor(?:y|ies)|gitrepositor(?:y|ies)|gateways?|httproutes?|clusterroles?|all)(?=[\\s,/]|$)))"),
    exemptEnv: "I_HAVE_A_KOPIUR_SNAPSHOT",
    reason: "Deleting a critical Kubernetes resource",
    alternative: "Confirm with the user before deleting cluster resources. If this is a planned PVC recreation with a verified snapshot, prefix the command with I_HAVE_A_KOPIUR_SNAPSHOT=1 (see .agents/skills/recreate-pvc); on Frostlink use 'mise run //kube/clusters/frostlink:restore-pvc' instead",
  },
  {
    id: "helm-mutation",
    pattern: new RegExp("^helm(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+(?:install|upgrade|uninstall|delete|rollback)\\b"),
    reason: "Direct helm mutations are not allowed \u2014 config lives in HelmRelease manifests",
    alternative: "Edit the HelmRelease values and apply via Flux",
  },
  {
    id: "helmfile-mutation",
    pattern: new RegExp("^helmfile\\b.*\\s(?:sync|apply|destroy|delete)(?=\\s|$)"),
    reason: "helmfile sync/apply/destroy/delete changes a live cluster outside GitOps",
    alternative: "Use the bootstrap tasks ('mise run //kube/clusters/frostlink/bootstrap:phase1' and the rebuild order in oci-rebuild.md), with the user watching",
  },
  {
    id: "flux-destructive",
    pattern: new RegExp("^flux(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+(?:delete|uninstall)\\b"),
    reason: "Destructive flux operation",
    alternative: "Confirm with the user before deleting Flux resources",
  },
  {
    id: "tofu-mutation",
    pattern: new RegExp("^(?:tofu|terraform)(?:\\s+-\\S+)*\\s+(?:apply|destroy|import|state)\\b"),
    reason: "A bare tofu/terraform write skips the repo's task wrapper, which sets the workspace, credentials and the import-first check",
    alternative: "Use the mise tasks: 'mise run //terraform:plan', and with the user's go-ahead 'mise run --yes //terraform:apply'",
  },
  {
    id: "talosctl-patch-machineconfig",
    pattern: new RegExp("^talosctl\\b.*\\spatch\\s+(?:machineconfig|mc)\\b"),
    reason: "talosctl patch machineconfig duplicates array fields (machine.files etc.) and can brick the node",
    alternative: "Artemis: 'mise run //kube/clusters/artemis/talos:apply-node <node>' or talosctl apply-config --file for full config replacement. Frostlink: a minimal DELTA patch file, or 'talosctl apply-config --file' \u2014 never pass kube/clusters/frostlink/talos/patches/controlplane.yaml, it is a gen-time patch and will strand the node",
  },
  {
    id: "talosctl-reset",
    pattern: new RegExp("^talosctl\\b.*\\s(?:reset|wipe)\\b"),
    reason: "talosctl reset/wipe is destructive and irreversible",
    alternative: "Confirm explicitly with the user before proceeding",
  },
  {
    id: "talosctl-single-node-outage",
    pattern: new RegExp("^talosctl\\b(?!(?:\\s+(?:-[nec]|--(?:nodes|endpoints|context|cluster|talosconfig|siderov1-keys-dir))(?:=\\S*|\\s+[^-\\s]\\S*))*\\s+(?:get|read|list|ls|logs|dmesg|events|version|health|containers|stats|processes|mounts|memory|disks|time|inspect)(?=\\s|$)).*\\s(?:upgrade|upgrade-k8s|reboot|shutdown)\\b"),
    exempt: new RegExp("(?:--context[ =]artemis(?:\\s|$)|kube/clusters/artemis/talosconfig)"),
    reason: "Frostlink is a single node \u2014 talosctl upgrade/reboot/shutdown is a FULL cluster outage with nothing to fail over to. This command does not select Artemis, so it may target Frostlink",
    alternative: "Frostlink: 'mise run //kube/clusters/frostlink/talos:upgrade <version>' (it resolves the schematic first), and only with the user watching. Artemis: 'mise run //kube/clusters/artemis/talos:upgrade-node <node>', or select Artemis in the command (--context artemis or its talosconfig path)",
  },
  {
    id: "rm-sensitive-path",
    pattern: new RegExp("^rm\\b(?=.*\\s(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)(?:\\s|$))(?=.*\\s(?:(?:~|\\$HOME|\\$\\{HOME\\})(?:/\\S*)?|/|/\\*|/(?:etc|var|usr|bin|sbin|lib|lib64|boot|root|opt)(?:/\\S*)?|/home(?:/[^/\\s]+(?:/[^/\\s]+)?)?/?|\\.\\.?/?)(?:\\s|$))"),
    on: "plain",
    reason: "Recursive delete on a sensitive path",
    alternative: "Confirm the exact path with the user before deleting. A path below /home/<user>/<dir>, such as a worktree, is not blocked",
  },
  {
    id: "mv-over-managed-dotfile",
    pattern: new RegExp("^mv\\b.*\\s(?:~|\\$HOME|/home/[A-Za-z][\\w.-]*)/(?:\\.claude|\\.config|\\.agents|\\.local/bin)/\\S*$"),
    on: "plain",
    reason: "mv into ~/.claude, ~/.config, ~/.agents or ~/.local/bin REPLACES a mise-managed symlink with a regular file, silently unlinking it from ~/.dotfiles \u2014 edits then stop reaching the repo",
    alternative: "Use `cp` instead of `mv`, which writes through the symlink and keeps it intact",
  },
]

const ALWAYS_ALLOW = new RegExp("^(?:kubectl|kubecolor|helm|helmfile|flux|talosctl|tofu|terraform|git)\\b(?=.*\\s--dry-run(?:=(?:client|server))?(?:\\s|$))")

const SENT = "\x00"
const ASSIGN = /^[A-Za-z_][A-Za-z0-9_]*\+?=/
const HEREDOC = /<<-?[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|(\\?)([^\s'"\\<>;&|()`$]+))/y
const SHELL_BEFORE = /(?:^|[\s;&|(])(?:bash|sh|zsh|dash|ksh)(?:\s+-\S+)*\s*$/
const SHELL_C = /^(?:bash|sh|zsh|dash|ksh)\b(?:\s+-\S+)*?\s+-[a-zA-Z]*c\s+(?:'([^']*)'|"((?:[^"\\]|\\.)*)"|(\S+))/
const EVAL = /^eval\s+([\s\S]+)$/
const KEYWORDS = new Set(["if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "time", "command", "builtin", "exec", "nohup"])
const UNKNOWN = /^(?:[<>]?_{3,}|\$\w+|\$\{[^}]*\})$/
const WRAPPERS = { sudo: "ugpCDRTU", env: "uCS", xargs: "nPLIdEsa", watch: "nd", nice: "n", timeout: "ks" }

function closeQuote(cmd, i) {
  const ansi = i > 0 && cmd[i - 1] === "$"
  let j = i + 1
  while (j < cmd.length && cmd[j] !== "'") j += ansi && cmd[j] === "\\" ? 2 : 1
  return Math.min(j + 1, cmd.length)
}

function clean(cmd) {
  const n = cmd.length
  const runs = []
  let out = ""
  let waiting = []
  const stack = ["n"]
  let i = 0
  while (i < n) {
    const c = cmd[i]
    const ctx = stack[stack.length - 1]
    if (c === "\\") {
      if (cmd[i + 1] !== "\n") out += cmd.slice(i, i + 2)
      i += 2
      continue
    }
    if (c === '"') {
      if (ctx === "d") stack.pop()
      else stack.push("d")
    } else if (c === "$" && cmd[i + 1] === "(") {
      stack.push("p")
      out += "$("
      i += 2
      continue
    } else if (c === "`") {
      if (ctx === "bt") stack.pop()
      else stack.push("bt")
    } else if (ctx === "d") {
      // quoted text
    } else if (c === "'") {
      const j = closeQuote(cmd, i)
      out += cmd.slice(i, j)
      i = j
      continue
    } else if (c === "(") {
      stack.push("p")
    } else if (c === ")") {
      if (ctx === "p") stack.pop()
    } else if (c === "#" && (!out || " \t\n;&|(`".includes(out[out.length - 1]))) {
      while (i < n && cmd[i] !== "\n" && !(ctx === "bt" && cmd[i] === "`")) i += 1
      continue
    } else if (cmd.startsWith("<<<", i)) {
      out += "<<<"
      i += 3
      continue
    } else if (c === "<") {
      HEREDOC.lastIndex = i
      const m = HEREDOC.exec(cmd)
      if (m) {
        const line = out.slice(out.lastIndexOf("\n") + 1)
        waiting.push([m[1] || m[2] || m[4], m[4] === undefined || m[3] !== "", SHELL_BEFORE.test(line)])
        out += m[0]
        i += m[0].length
        continue
      }
    } else if (c === "\n") {
      for (const [tag, quoted, feedsShell] of waiting) {
        const lines = cmd.slice(i + 1).split("\n")
        const end = lines.findIndex((x) => x.trim() === tag)
        if (end < 0) break
        const body = lines.slice(0, end).join("\n")
        if (feedsShell) runs.push(body)
        if (!quoted) runs.push(': "' + body.replaceAll('"', "") + '"')
        i += lines.slice(0, end + 1).join("\n").length + 1
      }
      waiting = []
    }
    out += c
    i += 1
  }
  return [out, runs]
}

function scan(cmd) {
  const n = cmd.length
  let b = ""
  const spans = []
  const opened = []
  const stack = ["n"]
  let i = 0
  const push = (ctx, start) => {
    stack.push(ctx)
    opened.push(start)
  }
  const pop = (end) => {
    stack.pop()
    const start = opened.pop()
    if (start !== null) spans.push([start, end, opened.filter((x) => x !== null).length])
  }
  while (i < n) {
    const c = cmd[i]
    const ctx = stack[stack.length - 1]
    if (c === "$" && cmd[i + 1] === "(") {
      push("p", i)
      b += SENT + SENT
      i += 2
    } else if (c === "`") {
      if (ctx === "bt") pop(i)
      else push("bt", i)
      b += SENT
      i += 1
    } else if (c === '"') {
      if (ctx === "d") pop(i)
      else push("d", null)
      b += c
      i += 1
    } else if (c === "\\") {
      const pair = cmd.slice(i, i + 2)
      b += ctx === "d" ? "_".repeat(pair.length) : pair
      i += 2
    } else if (ctx === "d") {
      b += "_"
      i += 1
    } else if (c === "'") {
      const j = closeQuote(cmd, i)
      b += j - i > 1 ? "'" + "_".repeat(j - i - 2) + "'" : "'"
      i = j
    } else if (c === "(") {
      push("p", i > 0 && "<>".includes(cmd[i - 1]) ? i : null)
      b += SENT
      i += 1
    } else if (c === ")") {
      if (ctx === "p") pop(i)
      b += SENT
      i += 1
    } else if (";|\n".includes(c)) {
      b += SENT
      i += 1
    } else if (c === "&") {
      b += (i > 0 && "<>".includes(cmd[i - 1])) || cmd[i + 1] === ">" ? c : SENT
      i += 1
    } else {
      b += c
      i += 1
    }
  }
  return [b, spans]
}

function segments(cmd) {
  const [bs, spans] = scan(cmd)
  const out = []
  const seen = new Set()
  const deepest = Math.max(-1, ...spans.map((x) => x[2]))
  for (let depth = 0; depth < deepest + 2; depth++) {
    let b = bs
    let o = cmd
    for (const [s, e, d] of spans) {
      if (d !== depth) continue
      const mask = "_".repeat(e + 1 - s)
      b = b.slice(0, s) + mask + b.slice(e + 1)
      o = o.slice(0, s) + mask + o.slice(e + 1)
    }
    let start = 0
    const padded = b + SENT
    for (let i = 0; i < padded.length; i++) {
      if (padded[i] !== SENT) continue
      const pair = [b.slice(start, i), o.slice(start, i)]
      const key = pair.join(SENT)
      if (i > start && !seen.has(key)) {
        seen.add(key)
        out.push(pair)
      }
      start = i + 1
    }
  }
  return out
}

const plainWord = (w) => w.replace(/[\\'"]/g, "")
const base = (w) => (w.includes("/") ? w.slice(w.lastIndexOf("/") + 1) : w)

function prepare(bseg, oseg) {
  const toks = [...bseg.matchAll(/\S+/g)].map((m) => [m.index, m.index + m[0].length])
  const assigns = []
  let k = 0
  while (k < toks.length) {
    const [s, e] = toks[k]
    if (ASSIGN.test(bseg.slice(s, e))) {
      assigns.push(plainWord(oseg.slice(s, e)))
      k += 1
      continue
    }
    const w = base(plainWord(oseg.slice(s, e)))
    if (KEYWORDS.has(w)) {
      k += 1
      continue
    }
    if (Object.prototype.hasOwnProperty.call(WRAPPERS, w)) {
      const takes = WRAPPERS[w]
      k += 1
      while (k < toks.length) {
        const t = plainWord(oseg.slice(toks[k][0], toks[k][1]))
        if (t === "--") {
          k += 1
          break
        }
        if (!t.startsWith("-")) break
        k += 1
        if (t.length === 2 && takes.includes(t[1]) && k < toks.length) k += 1
      }
      if (w === "timeout" && k < toks.length) k += 1
      continue
    }
    break
  }
  if (k >= toks.length) return null
  const e = toks[k][1]
  const word = base(plainWord(oseg.slice(toks[k][0], e)))
  const cmdB = (word + bseg.slice(e)).trim()
  const cmdO = (word + oseg.slice(e)).trim()
  const words = [...cmdB.matchAll(/\S+/g)]
    .map((m) => plainWord(cmdO.slice(m.index, m.index + m[0].length).replaceAll("$'", "'")).replace(/\s/g, "_"))
    .filter((w) => !UNKNOWN.test(w))
    .join(" ")
  return [cmdB, cmdO, cmdO.replace(/['"]/g, ""), words, assigns]
}

function miseExec(cmdB, cmdO) {
  const toks = [...cmdB.matchAll(/\S+/g)]
  const at = toks.map((m) => m.index)
  const words = toks.map((m) => plainWord(cmdO.slice(m.index, m.index + m[0].length)))
  if (words[0] !== "mise") return []
  let k = 1
  while (k < words.length && words[k] !== "exec" && words[k] !== "x") {
    if (!words[k].startsWith("-") && !words[k - 1].startsWith("-")) return []
    k += 1
  }
  for (let j = k + 1; j < words.length; j++) {
    if (words[j] === "--") return j + 1 < words.length ? [cmdO.slice(at[j + 1])] : []
    const m = /^(?:--command|-c)(?:=|\s+|(?=['"]))/.exec(cmdO.slice(at[j]))
    if (m) return shellBodies("bash -c " + cmdO.slice(at[j] + m[0].length))
  }
  return []
}

function shellBodies(cmdO) {
  let m = SHELL_C.exec(cmdO)
  if (m) {
    if (m[1] !== undefined) return [m[1]]
    if (m[2] !== undefined) return [m[2].replaceAll('\\"', '"')]
    return [m[3]]
  }
  m = EVAL.exec(cmdO)
  if (m) {
    let body = m[1].trim()
    if (body.length >= 2 && body[0] === body[body.length - 1] && "'\"".includes(body[0])) body = body.slice(1, -1)
    return [body]
  }
  return []
}

function judge(cmd, depth = 0) {
  const [text, runs] = clean(cmd)
  if (depth < 3) {
    for (const body of runs) {
      const v = judge(body, depth + 1)
      if (v) return v
    }
  }
  for (const [bseg, oseg] of segments(text)) {
    const prep = prepare(bseg, oseg)
    if (!prep) continue
    const [cmdB, cmdO, plain, words, assigns] = prep
    if (depth < 3) {
      for (const body of [...shellBodies(cmdO), ...miseExec(cmdB, cmdO)]) {
        const v = judge(body, depth + 1)
        if (v) return v
      }
    }
    if (ALWAYS_ALLOW.test(cmdB)) continue
    for (const rule of RULES) {
      if (![rule.on === "plain" ? plain : cmdB, words].some((x) => rule.pattern.test(x))) continue
      if (rule.exempt && rule.exempt.test(plain)) continue
      if (rule.exemptEnv && assigns.includes(rule.exemptEnv + "=1")) continue
      return rule
    }
  }
  return null
}

function guard(tool, input) {
  if (tool !== "bash") return
  if (typeof input?.command !== "string") throw new Error("BLOCKED: Missing shell command")
  const rule = judge(input.command)
  if (rule) throw new Error(`BLOCKED: ${rule.reason}\nAlternative: ${rule.alternative}`)
}

export default {
  id: "home-infra.guard-destructive",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", (event) => guard(event.tool, event.input))
  },
  async server() {
    return {
      "tool.execute.before": (input, output) => guard(input.tool, output.args),
    }
  },
}
