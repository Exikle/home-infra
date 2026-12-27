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

const ASSIGN = /^[A-Za-z_][A-Za-z0-9_]*\+?=/
const HEREDOC = /<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|(\\?)([^\s'"\\<>;&|()`$]+))/y
const BRACE = /\$\{[!#]?\w*(?:\[[^\]]*\])?([%#/]?)/y
const SHELL = "(?:bash|sh|zsh|dash|ksh)"
const SHELL_OPTS = "(?:\\s+[-+]\\w*o\\s+\\w+|\\s+[-+]\\S+)"
const QUOTED = `(?:'([^']*)'|"((?:[^"\\\\]|\\\\.)*)"|(\\S+))`
const SHELL_STDIN = new RegExp(`(?:^|[\\s/])${SHELL}${SHELL_OPTS}*?(?:\\s+-s(?:\\s.*)?|\\s+-)?(?:\\s*\\d*[<>]+&?\\s*[^\\s<>]+)*\\s*$`, "s")
const SHELL_C = new RegExp(`^${SHELL}\\b${SHELL_OPTS}*?\\s+-[a-zA-Z]*c\\s+${QUOTED}`)
const SHELL_STRING = new RegExp(`^${SHELL}\\b[^'"]*?<<<\\s*${QUOTED}`)
const EVAL = /^eval\s+([\s\S]+)$/
const KEYWORDS = new Set(["if", "then", "else", "elif", "do", "while", "until", "!", "{", "}"])
const UNKNOWN = /^(?:[<>]?_{3,}|\$\w+|\$\{.*\})$/
const REDIRECT = /^(?:\d*|&)[<>]+[&|]?([\s\S]*)$/
const WRAPPERS = {
  sudo: "ugpCDRTU", env: "uCS", xargs: "nPLIdEsa", watch: "nd", nice: "n", timeout: "ks",
  time: "fo", command: "", builtin: "", exec: "a", nohup: "", setsid: "", stdbuf: "ioe",
}

// See split() in the Python flavour.
function split(cmd, heredoc = false) {
  const n = cmd.length
  const found = []
  const scripts = []
  let waiting = []
  let broken = false
  const open = (closes, arithmetic = false, stack = []) => ({ closes, stack, b: "", o: "", last: "", arithmetic })
  const frames = [open("", false, heredoc ? ["h"] : [])]
  const top = () => frames[frames.length - 1]
  const add = (masked, text) => {
    const f = top()
    f.b += masked
    f.o += text
    f.last = text
  }
  const flush = () => {
    const f = top()
    if (f.o && !f.stack.includes("h")) found.push([f.b, f.o])
    f.b = f.o = f.last = ""
  }
  const close = () => {
    flush()
    frames.pop()
    add("___", "___")
  }
  let i = 0
  while (i < n) {
    const c = cmd[i]
    const { closes, stack, arithmetic } = top()
    const ctx = stack[stack.length - 1] ?? ""
    const text = ctx === "" || ctx === "p" || ctx === "a"
    let m
    if (c === "\\") {
      const pair = cmd.slice(i, i + 2)
      if (pair !== "\\\n") add(text ? pair : "_".repeat(pair.length), pair)
      i += 2
    } else if (cmd.startsWith("$(", i)) {
      frames.push(open(")", cmd.startsWith("$((", i)))
      i += 2
    } else if (c === "`") {
      if (closes === "`") {
        broken ||= stack.length > 0
        close()
      } else frames.push(open("`"))
      i += 1
    } else if (cmd.startsWith("${", i)) {
      BRACE.lastIndex = i
      stack.push(text || ctx === "{" || BRACE.exec(cmd)[1] ? "{" : "}")
      add("${", "${")
      i += 2
    } else if (c === '"' && ctx !== "h") {
      if (ctx === "d") stack.pop()
      else stack.push("d")
      add(text || ctx === "d" ? c : "_", c)
      i += 1
    } else if (c === "}" && (ctx === "{" || ctx === "}")) {
      stack.pop()
      add(c, c)
      i += 1
    } else if (c === "'" && (text || ctx === "{")) {
      const ansi = i > 0 && cmd[i - 1] === "$"
      let j = i + 1
      while (j < n && cmd[j] !== "'") j += ansi && cmd[j] === "\\" ? 2 : 1
      broken ||= j >= n
      j = Math.min(j, n)
      add("'" + "_".repeat(j - i - 1), cmd.slice(i, j))
      if (j < n) add("'", "'")
      i = j + 1
    } else if (!text) {
      add("_", c)
      i += 1
    } else if (c === "(") {
      if (i > 0 && "<>".includes(cmd[i - 1])) frames.push(open(")"))
      else {
        flush()
        stack.push(cmd.startsWith("((", i) ? "a" : "p")
      }
      i += 1
    } else if (c === ")") {
      if (!stack.length && closes === ")") close()
      else {
        flush()
        stack.pop()
      }
      i += 1
    } else if (c === "#" && ["", " ", "\t"].includes(top().last)) {
      while (i < n && cmd[i] !== "\n" && !(closes === "`" && cmd[i] === "`")) i += 1
    } else if (cmd.startsWith("<<<", i)) {
      add("<<<", "<<<")
      i += 3
    } else if (c === "<" && !arithmetic && !stack.includes("a") && ((HEREDOC.lastIndex = i), (m = HEREDOC.exec(cmd)))) {
      waiting.push([m[2] || m[3] || m[5], m[1] !== "", m[5] === undefined || m[4] !== "", found.length])
      add("<<_", "<<_")
      i += m[0].length
    } else if (c === "\n") {
      flush()
      i += 1
      for (const [tag, tabs, quoted, first] of waiting) {
        let k = i
        let end = -1
        while (k < n) {
          end = cmd.indexOf("\n", k)
          if (end < 0) end = n
          const line = cmd.slice(k, end)
          if ((tabs ? line.replace(/^\t+/, "") : line) === tag) break
          k = end + 1
        }
        if (k >= n) continue
        const body = cmd.slice(i, k)
        if (found.slice(first).some(([b]) => SHELL_STDIN.test(b))) scripts.push(body)
        if (!quoted) {
          const inner = split(body, true)
          found.push(...inner[0])
          scripts.push(...inner[1])
          broken ||= inner[2]
        }
        i = end + 1
      }
      waiting = []
    } else if (";|".includes(c) || (c === "&" && !(i > 0 && "<>".includes(cmd[i - 1])) && cmd[i + 1] !== ">")) {
      flush()
      i += 1
    } else {
      add(c, c)
      i += 1
    }
  }
  broken ||= frames.length > 1 || frames[0].stack.some((x) => x !== "h")
  while (frames.length > 1) close()
  flush()
  return [found, scripts, broken]
}

const plainWord = (w) => w.replace(/\$(?=['"])|[\\'"]/g, "").replace(/\s/g, "_")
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
    if (KEYWORDS.has(w) || UNKNOWN.test(plainWord(oseg.slice(s, e)))) {
      k += 1
      continue
    }
    const m = REDIRECT.exec(bseg.slice(s, e))
    if (m) {
      k += m[1] ? 1 : 2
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
  const words = []
  let skip = false
  for (const m of cmdB.matchAll(/\S+/g)) {
    const w = plainWord(cmdO.slice(m.index, m.index + m[0].length))
    const r = REDIRECT.exec(m[0])
    if (skip || r) skip = !skip && !r[1]
    else if (!words.length || !UNKNOWN.test(w)) words.push(w)
    else if (words[words.length - 1].startsWith("-")) words.push("$_")
  }
  return [cmdB, cmdO, cmdO.replace(/['"]/g, ""), words.join(" "), assigns]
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
  let m = SHELL_C.exec(cmdO) ?? SHELL_STRING.exec(cmdO)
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
  const [found, scripts, broken] = split(cmd)
  // bash cannot run this, or it was misread. Check every line on its own as well.
  if (broken) for (const line of cmd.split("\n")) found.push(...split(line)[0])
  const preps = [...new Map(found.map((x) => [x.join("\x00"), x])).values()].map((x) => prepare(...x)).filter(Boolean)
  if (depth < 8) {
    for (const body of [...scripts, ...preps.flatMap((p) => [...shellBodies(p[1]), ...miseExec(p[0], p[1])])]) {
      const v = judge(body, depth + 1)
      if (v) return v
    }
  }
  for (const [cmdB, , plain, words, assigns] of preps) {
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
