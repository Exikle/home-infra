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
    pattern: new RegExp("^rm\\b(?=.*\\s(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)(?:\\s|$))(?=.*\\s(?:(?:~|\\$HOME|\\$\\{HOME(?::[^}]*)?\\})(?:/\\S*)?|/|/\\*|/(?:etc|var|usr|bin|sbin|lib|lib64|boot|root|opt)(?:/\\S*)?|/home(?:/[^/\\s]+(?:/[^/\\s]+)?)?/?|\\.\\.?/?)(?:\\s|$))"),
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
const HEREDOC = /<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|(\\?)(?!\d+(?:[\s;&|)\]]|$))([^\s'"\\<>;&|()`$]+))/y
const BRACE = /\$\{[!#]?\w*(?:\[[^\]]*\])?([%#/]?)/y
const SHELLS = new Set(["bash", "sh", "zsh", "dash", "ksh"])
const KEYWORDS = new Set(["if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "coproc"])
const UNKNOWN = /^(?:[<>]?_{3,}|\$\w+|\$\{.*\})$/
const REDIRECT = /^(?:\d*|&)[<>]+[&|]?([\s\S]*)$/
const WRAPPERS = {
  sudo: "ugpCDRTU", env: "uC", xargs: "nPLIdEsa", watch: "nq", nice: "n", timeout: "ks",
  time: "fo", command: "", builtin: "", exec: "a", nohup: "", setsid: "", stdbuf: "ioe",
}

const LONG = new RegExp(
  "^--(?:user|group|other-user|host|prompt|chdir|chroot|role|type|close-from|command-timeout|signal|kill-after|adjustment" +
    "|unset|interval|equexit|max-args|max-procs|max-chars|delimiter|arg-file|format|output|input|error)$",
)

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
    if (f.o && !f.stack.includes("h")) {
      found.push([f.b, f.o])
      const words = f.b.match(/\S+/g) ?? []
      const first = words.find((w) => !KEYWORDS.has(w))
      if (first === "case" && words[words.length - 1] !== "esac") f.stack.push("c")
      else if (first === "esac" && f.stack[f.stack.length - 1] === "c") f.stack.pop()
    }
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
    const text = ctx === "" || ctx === "p" || ctx === "a" || ctx === "c"
    let m
    if (c === "\\") {
      const pair = cmd.slice(i, i + 2)
      if (pair !== "\\\n") add(text ? pair.replace(/\s/g, "_") : "_".repeat(pair.length), pair)
      i += 2
    } else if (cmd.startsWith("$(", i)) {
      frames.push(open(")", cmd.startsWith("$((", i)))
      i += 2
    } else if (c === "`") {
      if (closes === "`") {
        flush()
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
      flush()
      if (!stack.length && closes === ")") close()
      else if (stack[stack.length - 1] !== "c") stack.pop()
      i += 1
    } else if (c === "#" && ["", " ", "\t"].includes(top().last)) {
      while (i < n && cmd[i] !== "\n" && !(closes === "`" && cmd[i] === "`")) i += 1
    } else if (cmd.startsWith("<<<", i)) {
      add("<<<", "<<<")
      i += 3
    } else if (cmd.startsWith(">|", i)) {
      add(">|", ">|")
      i += 2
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
        if (found.slice(first).some((x) => feedsShell(tokens(...x)))) scripts.push(body)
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
  flush()
  broken ||= frames.length > 1 || frames[0].stack.some((x) => x !== "h")
  while (frames.length > 1) close()
  flush()
  return [found, scripts, broken]
}

const plainWord = (w) => w.replace(/\$(?=['"])|[\\'"]/g, "").replace(/\s/g, "_")
const base = (w) => (w.includes("/") ? w.slice(w.lastIndexOf("/") + 1) : w)
const tokens = (bseg, oseg) => [...bseg.matchAll(/\S+/g)].map((m) => [m[0], oseg.slice(m.index, m.index + m[0].length)])

// The text bash makes of one word.
function unquote(w) {
  const n = w.length
  let out = ""
  let i = 0
  while (i < n) {
    if (w[i] === "$" && (w[i + 1] === "'" || w[i + 1] === '"')) i += 1
    const c = w[i]
    i += 1
    if (c === "\\") {
      out += w[i] ?? ""
      i += 1
    } else if (c === "'" || c === '"') {
      const ansi = c === "'" && w[i - 2] === "$"
      while (i < n && w[i] !== c) {
        if (w[i] === "\\" && i + 1 < n && (ansi || (c === '"' && '"\\$`'.includes(w[i + 1])))) {
          i += 1
          out += ansi ? ({ n: "\n", t: "\t" }[w[i]] ?? w[i]) : w[i]
        } else out += w[i]
        i += 1
      }
      i += 1
    } else out += c
  }
  return out
}

function prepare(bseg, oseg) {
  let toks = tokens(bseg, oseg)
  const assigns = []
  let k = 0
  while (k < toks.length) {
    const [b, o] = toks[k]
    if (ASSIGN.test(b)) {
      assigns.push(plainWord(o))
      k += 1
      continue
    }
    const w = base(plainWord(o))
    if (KEYWORDS.has(w) || UNKNOWN.test(plainWord(o))) {
      k += 1
      continue
    }
    if (w === "function") {
      k += 2
      continue
    }
    const m = REDIRECT.exec(b)
    if (m) {
      k += m[1] ? 1 : 2
      continue
    }
    if (Object.prototype.hasOwnProperty.call(WRAPPERS, w)) {
      const takes = WRAPPERS[w]
      k += 1
      while (k < toks.length) {
        const t = plainWord(toks[k][1])
        if (t === "--") {
          k += 1
          break
        }
        if (!t.startsWith("-")) break
        k += 1
        const value = [...t].findIndex((x, j) => j > 0 && (takes.includes(x) || (w === "xargs" && "iel".includes(x))))
        if (LONG.test(t) || (t[1] !== "-" && value > 0 && value === t.length - 1 && takes.includes(t[value]))) k += 1
      }
      if (w === "timeout") k += 1
      continue
    }
    break
  }
  if (k >= toks.length) return null
  toks = toks.slice(k)
  const word = base(plainWord(toks[0][1]))
  const named = [[word, word], ...toks.slice(1)]
  const words = []
  let skip = false
  for (let [b, o] of named) {
    const r = REDIRECT.exec(b)
    if (skip || r) {
      skip = !skip && !r[1]
      continue
    }
    const at = b.search(/&?[<>]/)
    if (at >= 0) {
      o = o.slice(0, at)
      skip = /^&?[<>]+[&|]?$/.test(b.slice(at))
    }
    const w = plainWord(o)
    if (!words.length || !UNKNOWN.test(w)) words.push(w)
    else if (words[words.length - 1].startsWith("-")) words.push("$_")
  }
  const plain = named.map((x) => x[1]).join(" ").replace(/['"]/g, "")
  return [named.map((x) => x[0]).join(" "), plain, words.join(" "), assigns, toks]
}

// What a shell call runs: the scripts in its arguments, and whether it reads one from stdin.
function shellRun(toks) {
  const scripts = []
  let command = false
  let stdin = false
  let ended = false
  let k = 1
  while (k < toks.length) {
    const [b, o] = toks[k]
    k += 1
    const r = REDIRECT.exec(b)
    const w = plainWord(o)
    if (r) {
      let value = o.slice(b.length - r[1].length)
      if (!value && k < toks.length) {
        value = toks[k][1]
        k += 1
      }
      if (b.startsWith("<<<")) scripts.push(unquote(value))
    } else if (!ended && (w[0] === "-" || w[0] === "+")) {
      if (w === "-" || w === "--") ended = true
      else if (w.startsWith("--")) k += w === "--rcfile" || w === "--init-file" ? 1 : 0
      else {
        command ||= w[0] === "-" && w.includes("c")
        stdin ||= w.includes("s")
        k += w.toLowerCase().includes("o") ? 1 : 0
      }
    } else if (command) return [[...scripts, unquote(o)], false]
    else if (!stdin) return [[], false]
    else ended = true
  }
  return [scripts, !command]
}

function feedsShell(toks) {
  const ssh = toks.findIndex((x) => base(plainWord(x[1])) === "ssh")
  if (ssh >= 0) {
    if (sshCommand(toks.slice(ssh)) === "bash") return true
    toks = toks.flatMap((x) => (unquote(x[1]).match(/\S+/g) ?? []).map((w) => [w, w]))
  }
  return toks.some((x, k) => SHELLS.has(base(plainWord(x[1]))) && shellRun(toks.slice(k))[1])
}

// The command that `mise exec` or `mise x` runs.
function miseExec(toks) {
  const words = toks.map((x) => plainWord(x[1]))
  let k = 1
  while (k < words.length && words[k] !== "exec" && words[k] !== "x") {
    if (!words[k].startsWith("-") && !words[k - 1].startsWith("-")) return []
    k += 1
  }
  for (let j = k + 1; j < words.length; j++) {
    if (words[j] === "--") return [toks.slice(j + 1).map((x) => x[1]).join(" ")]
    if (words[j] === "-c" || words[j] === "--command") return toks.slice(j + 1, j + 2).map((x) => unquote(x[1]))
    const m = /^(?:--command=|-c=?)/.exec(words[j])
    if (m) return [unquote(toks[j][1]).slice(m[0].length)]
  }
  return []
}

// The command that ssh runs on the other machine. Without one, a login shell reads stdin.
function sshCommand(toks) {
  let host = false
  let ended = false
  const command = []
  let here = ""
  let k = 1
  while (k < toks.length) {
    const [b, o] = toks[k]
    k += 1
    const r = REDIRECT.exec(b)
    const w = unquote(o)
    if (r) {
      let value = o.slice(b.length - r[1].length)
      if (!value && k < toks.length) {
        value = toks[k][1]
        k += 1
      }
      if (b.startsWith("<<<")) here = " <<< " + value
    } else if (command.length) command.push(w)
    else if (w === "--" && !ended) ended = true
    else if (w.startsWith("-") && !ended) {
      const value = [...w].findIndex((x, j) => j > 0 && "BbcDEeFIiJLlmOoPpQRSWw".includes(x))
      k += value > 0 && value === [...w].length - 1 ? 1 : 0
    } else if (!host) host = true
    else command.push(w)
  }
  return host ? (command.join(" ") || "bash") + here : ""
}

// The commands that one command runs from its own arguments.
function bodies(toks) {
  const first = unquote(toks[0][1])
  const w = base(first)
  if (SHELLS.has(w)) return shellRun(toks)[0]
  if (w === "mise") return miseExec(toks)
  if (w === "ssh") return [sshCommand(toks)]
  const rest = toks.slice(1).map((x) => unquote(x[1]))
  if (w === "eval") return [rest.join(" ")]
  if (w === "trap") return rest.filter((x) => x !== "--").slice(0, 1)
  if (/\s/.test(first)) return [[first, ...rest].join(" ")]
  return []
}

function judge(cmd, depth = 0) {
  const [found, scripts, broken] = split(cmd)
  // bash cannot run this, or it was misread. Check every line on its own as well.
  if (broken) for (const line of cmd.split("\n")) found.push(...split(line)[0])
  const preps = [...new Map(found.map((x) => [x.join("\x00"), x])).values()].map((x) => prepare(...x)).filter(Boolean)
  if (depth < 8) {
    for (const body of [...scripts, ...preps.flatMap((p) => bodies(p[4]))]) {
      const v = judge(body, depth + 1)
      if (v) return v
    }
  }
  for (const [cmdB, plain, words, assigns] of preps) {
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
  if (tool !== "shell" && tool !== "bash") return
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
