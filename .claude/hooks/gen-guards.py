#!/usr/bin/env python3
"""Generate the destructive-command guards from guard-rules.json.

Claude Code and Codex share the bash hook and embedded Python engine. OpenCode uses
JavaScript. All three use guard-rules.json. The Codex guard is installed from dotfiles;
--codex writes it there.
Use --check to detect drift and run guard-cases.json against the generated guards.

How a command is judged (identical in both runtimes):
  1. split() reads the text once, the way bash does: it joins backslash-newline, drops
     # comments and cuts at ; && || | & ( ) and newline, masking quoted text.
  2. $( ), backticks, <( ) and >( ) are commands of their own. The command around them
     is checked whole, with the substitution masked.
  3. A heredoc body is data and is dropped, unless the line feeds it to a shell, also over
     ssh, where it is a script that runs. With an unquoted tag, bash still runs the $( ) and
     backticks in the body, so those are checked too.
  4. Text that ends inside a quote or bracket was misread or cannot run, so every line of
     it is checked on its own as well.
  5. Strip leading VAR=val assignments, redirects and wrapper words (sudo, env, exec,
     xargs, time, watch, ...). The next word is the command; rules match from there with ^,
     both as typed and with quotes, backslashes and redirects removed. Words only known
     when it runs ($VAR, a masked substitution) are left out of the second form.
  6. bash|sh|zsh -c '...', bash <<< '...', eval, trap, watch '...' and mise exec|x re-check
     the command they run.
The bash and Codex guards stop after 3 seconds and block, because Claude Code lets a call
through when its hook times out.
A guarded word therefore counts only in command position: grep 'kubectl apply' and a
file called notes-on-kubectl-apply.md are not commands.

Usage:
    gen-guards.py [--repo-root DIR] [--codex FILE] [--check]
"""

from __future__ import annotations

import argparse
import concurrent.futures
import difflib
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BANNER = """# GENERATED FILE — do not edit here.
# Source:     .claude/hooks/guard-rules.json
# Regenerate: python3 .claude/hooks/gen-guards.py
# Verified:   python3 .claude/hooks/gen-guards.py --check   (runs in pre-commit)"""

CODEX_BANNER = """# GENERATED FILE — do not edit here.
# Source:     home-infra .claude/hooks/guard-rules.json
# Regenerate: from home-infra, python3 .claude/hooks/gen-guards.py --codex <this file>"""

# The judging engine, Python flavour. Rules are injected as JSON. Keep it in step with
# ENGINE_JS below: --check runs the same cases against both.
# Exit codes: 0 allow (stdout may carry a PreToolUse "ask" decision), 2 block.
ENGINE_PY = r'''
import json, re, signal, sys

RULES = json.loads(r"""__RULES__""")
ALWAYS_ALLOW = re.compile(r"""__ALWAYS_ALLOW__""")

ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
HEREDOC = re.compile(r"""<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|(\\?)(?!\d+(?:[\s;&|)\]]|$))([^\s'"\\<>;&|()`$]+))""")
BRACE = re.compile(r"\$\{[!#]?\w*(?:\[[^\]]*\])?([%#/]?)", re.A)
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "coproc"}
UNKNOWN = re.compile(r"[<>]?_{3,}|\$\w+|\$\{.*\}", re.A)
REDIRECT = re.compile(r"(?:\d*|&)[<>]+[&|]?(.*)", re.S)
WRAPPERS = {"sudo": "ugpCDRTU", "env": "uC", "xargs": "nPLIdEsa", "watch": "nq", "nice": "n", "timeout": "ks",
            "time": "fo", "command": "", "builtin": "", "exec": "a", "nohup": "", "setsid": "", "stdbuf": "ioe"}
LONG = re.compile(r"--(?:user|group|other-user|host|prompt|chdir|chroot|role|type|close-from|command-timeout|signal|kill-after|adjustment"
                  r"|unset|interval|equexit|max-args|max-procs|max-chars|delimiter|arg-file|format|output|input|error)")


def split(cmd, heredoc=False):
    """Read the text once, the way bash does. Returns the simple commands as (masked,
    original) pairs of equal length, the scripts a heredoc feeds to a shell, and whether
    the text ended inside a quote or bracket. With heredoc, cmd is a heredoc body: only its
    substitutions are commands."""
    n = len(cmd)
    found, scripts, waiting = [], [], []
    broken = False
    # One frame per command substitution: what closes it, its open quotes and brackets, and
    # the command being read. "d" is "...", "{" is ${ } where '...' quotes, "}" is ${ } where
    # it does not, "p" is ( ), "a" is (( )), "c" is case ... esac, where ) ends a pattern.
    frames = [["", ["h"] if heredoc else [], [], [], False]]
    i = 0

    def add(masked, text):
        frames[-1][2].append(masked)
        frames[-1][3].append(text)

    def flush():
        _, stack, b, o, _ = frames[-1]
        if o and "h" not in stack:
            b = "".join(b)
            found.append((b, "".join(o)))
            words = re.findall(r"\S+", b)
            first = next((w for w in words if w not in KEYWORDS), "")
            if first == "case" and words[-1] != "esac":
                stack.append("c")
            elif first == "esac" and stack and stack[-1] == "c":
                stack.pop()
        frames[-1][2], frames[-1][3] = [], []

    def close():
        flush()
        frames.pop()
        add("___", "___")

    while i < n:
        c = cmd[i]
        closes, stack, _, o, arithmetic = frames[-1]
        ctx = stack[-1] if stack else ""
        text = ctx in ("", "p", "a", "c")
        if c == "\\":
            pair = cmd[i : i + 2]
            if pair != "\\\n":
                add(re.sub(r"\s", "_", pair) if text else "_" * len(pair), pair)
            i += 2
        elif cmd.startswith("$(", i):
            frames.append([")", [], [], [], cmd.startswith("$((", i)])
            i += 2
        elif c == "`":
            if closes == "`":
                flush()
                broken = broken or bool(stack)
                close()
            else:
                frames.append(["`", [], [], [], False])
            i += 1
        elif cmd.startswith("${", i):
            m = BRACE.match(cmd, i)
            stack.append("{" if text or ctx == "{" or m.group(1) else "}")
            add("${", "${")
            i += 2
        elif c == '"' and ctx != "h":
            stack.pop() if ctx == "d" else stack.append("d")
            add('"' if text or ctx == "d" else "_", c)
            i += 1
        elif c == "}" and ctx in ("{", "}"):
            stack.pop()
            add(c, c)
            i += 1
        elif c == "'" and (text or ctx == "{"):
            ansi = i > 0 and cmd[i - 1] == "$"
            j = i + 1
            while j < n and cmd[j] != "'":
                j += 2 if ansi and cmd[j] == "\\" else 1
            broken = broken or j >= n
            j = min(j, n)
            add("'" + "_" * (j - i - 1), cmd[i:j])
            if j < n:
                add("'", "'")
            i = j + 1
        elif not text:
            add("_", c)
            i += 1
        elif c == "(":
            if i > 0 and cmd[i - 1] in "<>":
                frames.append([")", [], [], [], False])
            else:
                flush()
                stack.append("a" if cmd.startswith("((", i) else "p")
            i += 1
        elif c == ")":
            flush()
            if not stack and closes == ")":
                close()
            elif stack and stack[-1] != "c":
                stack.pop()
            i += 1
        elif c == "#" and (not o or o[-1] in " \t"):
            while i < n and cmd[i] != "\n" and not (closes == "`" and cmd[i] == "`"):
                i += 1
        elif cmd.startswith("<<<", i):
            add("<<<", "<<<")
            i += 3
        elif cmd.startswith(">|", i):
            add(">|", ">|")
            i += 2
        elif c == "<" and not arithmetic and "a" not in stack and HEREDOC.match(cmd, i):
            m = HEREDOC.match(cmd, i)
            waiting.append((m.group(2) or m.group(3) or m.group(5), bool(m.group(1)), m.group(5) is None or m.group(4) != "", len(found)))
            add("<<_", "<<_")
            i = m.end()
        elif c == "\n":
            flush()
            i += 1
            for tag, tabs, quoted, first in waiting:
                k = i
                while k < n:
                    end = cmd.find("\n", k)
                    end = n if end < 0 else end
                    line = cmd[k:end]
                    if (line.lstrip("\t") if tabs else line) == tag:
                        break
                    k = end + 1
                else:
                    continue
                body = cmd[i:k]
                if any(feeds_shell(tokens(*x)) for x in found[first:]):
                    scripts.append(body)
                if not quoted:
                    inner = split(body, True)
                    found.extend(inner[0])
                    scripts.extend(inner[1])
                    broken = broken or inner[2]
                i = end + 1
            waiting = []
        elif c in ";|" or (c == "&" and not (i > 0 and cmd[i - 1] in "<>") and cmd[i + 1 : i + 2] != ">"):
            flush()
            i += 1
        else:
            add(c, c)
            i += 1
    flush()
    broken = broken or len(frames) > 1 or any(x != "h" for x in frames[0][1])
    while len(frames) > 1:
        close()
    flush()
    return found, scripts, broken


def plain_word(w):
    return re.sub(r"\s", "_", re.sub(r"\$(?=['\"])|[\\'\"]", "", w))


def unquote(w):
    """The text bash makes of one word."""
    out = []
    n = len(w)
    i = 0
    while i < n:
        if w[i] == "$" and w[i + 1 : i + 2] in ("'", '"'):
            i += 1
        c = w[i]
        i += 1
        if c == "\\":
            out.append(w[i : i + 1])
            i += 1
        elif c in "'\"":
            ansi = c == "'" and w[i - 2 : i - 1] == "$"
            while i < n and w[i] != c:
                if w[i] == "\\" and i + 1 < n and (ansi or (c == '"' and w[i + 1] in '"\\$`')):
                    i += 1
                    out.append({"n": "\n", "t": "\t"}.get(w[i], w[i]) if ansi else w[i])
                else:
                    out.append(w[i])
                i += 1
            i += 1
        else:
            out.append(c)
    return "".join(out)


def tokens(bseg, oseg):
    return [(m.group(), oseg[m.start() : m.end()]) for m in re.finditer(r"\S+", bseg)]


def base(w):
    return w.rsplit("/", 1)[-1] if "/" in w else w


def prepare(bseg, oseg):
    toks = tokens(bseg, oseg)
    assigns = []
    k = 0
    while k < len(toks):
        b, o = toks[k]
        if ASSIGN.match(b):
            assigns.append(plain_word(o))
            k += 1
            continue
        w = base(plain_word(o))
        if w in KEYWORDS or UNKNOWN.fullmatch(plain_word(o)):
            k += 1
            continue
        if w == "function":
            k += 2
            continue
        m = REDIRECT.fullmatch(b)
        if m:
            k += 1 if m.group(1) else 2
            continue
        if w in WRAPPERS:
            takes = WRAPPERS[w]
            k += 1
            while k < len(toks):
                t = plain_word(toks[k][1])
                if t == "--":
                    k += 1
                    break
                if not t.startswith("-"):
                    break
                k += 1
                # xargs -i, -e and -l keep the rest of their word as their value.
                value = next((j for j, x in enumerate(t[1:], 2) if x in takes or (w == "xargs" and x in "iel")), 0)
                if LONG.fullmatch(t) or (t[1:2] != "-" and value == len(t) and t[-1] in takes):
                    k += 1
            if w == "timeout":
                k += 1
            continue
        break
    if k >= len(toks):
        return None
    toks = toks[k:]
    word = base(plain_word(toks[0][1]))
    named = [(word, word)] + toks[1:]
    cmd_o = " ".join(o for _, o in named)
    words = []
    skip = False
    for b, o in named:
        r = REDIRECT.fullmatch(b)
        if skip or r:
            skip = not skip and not r.group(1)
            continue
        m = re.search(r"&?[<>]", b)
        if m:
            o = o[: m.start()]
            skip = re.fullmatch(r"&?[<>]+[&|]?", b[m.start() :]) is not None
        w = plain_word(o)
        if not words or not UNKNOWN.fullmatch(w):
            words.append(w)
        elif words[-1].startswith("-"):
            words.append("$_")
    return " ".join(b for b, _ in named), re.sub(r"['\"]", "", cmd_o), " ".join(words), tuple(assigns), tuple(toks)


def shell_run(toks):
    """What a shell call runs: the scripts in its arguments, and whether it reads one from stdin."""
    scripts = []
    command = stdin = ended = False
    k = 1
    while k < len(toks):
        b, o = toks[k]
        k += 1
        r = REDIRECT.fullmatch(b)
        w = plain_word(o)
        if r:
            value = o[r.start(1) :]
            if not value and k < len(toks):
                value = toks[k][1]
                k += 1
            if b.startswith("<<<"):
                scripts.append(unquote(value))
        elif not ended and w[:1] in ("-", "+"):
            if w in ("-", "--"):
                ended = True
            elif w.startswith("--"):
                k += w in ("--rcfile", "--init-file")
            else:
                command = command or (w[0] == "-" and "c" in w)
                stdin = stdin or "s" in w
                k += "o" in w.lower()
        elif command:
            return scripts + [unquote(o)], False
        elif not stdin:
            return [], False
        else:
            ended = True
    return scripts, not command


def feeds_shell(toks):
    ssh = next((k for k, (_, o) in enumerate(toks) if base(plain_word(o)) == "ssh"), None)
    if ssh is not None:
        if ssh_command(toks[ssh:]) == "bash":
            return True
        toks = [(w, w) for _, o in toks for w in unquote(o).split()]
    return any(base(plain_word(o)) in SHELLS and shell_run(toks[k:])[1] for k, (_, o) in enumerate(toks))


def mise_exec(toks):
    """The command that `mise exec` or `mise x` runs."""
    words = [plain_word(o) for _, o in toks]
    k = 1
    while k < len(words) and words[k] not in ("exec", "x"):
        if not words[k].startswith("-") and not words[k - 1].startswith("-"):
            return []
        k += 1
    for j in range(k + 1, len(words)):
        if words[j] == "--":
            return [" ".join(o for _, o in toks[j + 1 :])]
        if words[j] in ("-c", "--command"):
            return [unquote(o) for _, o in toks[j + 1 : j + 2]]
        m = re.match(r"--command=|-c=?", words[j])
        if m:
            return [unquote(toks[j][1])[m.end() :]]
    return []


def ssh_command(toks):
    """The command that ssh runs on the other machine. Without one, a login shell reads stdin."""
    host = ended = False
    command = []
    here = ""
    k = 1
    while k < len(toks):
        b, o = toks[k]
        k += 1
        r = REDIRECT.fullmatch(b)
        w = unquote(o)
        if r:
            value = o[r.start(1) :]
            if not value and k < len(toks):
                value = toks[k][1]
                k += 1
            if b.startswith("<<<"):
                here = " <<< " + value
        elif command:
            command.append(w)
        elif w == "--" and not ended:
            ended = True
        elif w.startswith("-") and not ended:
            value = next((j for j, x in enumerate(w[1:], 2) if x in "BbcDEeFIiJLlmOoPpQRSWw"), 0)
            k += value == len(w)
        elif not host:
            host = True
        else:
            command.append(w)
    return (" ".join(command) or "bash") + here if host else ""


def bodies(toks):
    """The commands that one command runs from its own arguments."""
    first = unquote(toks[0][1])
    w = base(first)
    if w in SHELLS:
        return shell_run(toks)[0]
    if w == "mise":
        return mise_exec(toks)
    if w == "ssh":
        return [ssh_command(toks)]
    rest = [unquote(o) for _, o in toks[1:]]
    if w == "eval":
        return [" ".join(rest)]
    if w == "trap":
        return [x for x in rest if x != "--"][:1]
    if re.search(r"\s", first):
        return [" ".join([first] + rest)]
    return []


def judge(cmd, sub, depth=0):
    """Return None (allow), ("ask", rule) or ("block", rule). A block outranks an ask."""
    verdict = None
    found, scripts, broken = split(cmd)
    if broken:
        # bash cannot run this, or it was misread. Check every line on its own as well.
        for line in cmd.split("\n"):
            found.extend(split(line)[0])
    preps = [p for p in (prepare(*seg) for seg in dict.fromkeys(found)) if p]
    if depth < 8:
        for body in scripts + [x for p in preps for x in bodies(p[4])]:
            v = judge(body, sub, depth + 1)
            if v and v[0] == "block":
                return v
            verdict = verdict or v
    for cmd_b, plain, words, assigns, _ in dict.fromkeys(preps):
        if ALWAYS_ALLOW.search(cmd_b):
            continue
        for r in RULES:
            if r.get("subagent_only") and not sub:
                continue
            if not any(re.search(r["pattern"], x) for x in (plain if r.get("on") == "plain" else cmd_b, words)):
                continue
            if r.get("exempt") and re.search(r["exempt"], plain):
                continue
            if r.get("exempt_env") and (r["exempt_env"] + "=1") in assigns:
                continue
            kind = r.get("decision", "block")
            if kind == "block":
                return ("block", r)
            if verdict is None:
                verdict = ("ask", r)
    return verdict


def main():
    # An agent can let a call through when its hook times out. Dying first blocks it.
    signal.alarm(3)
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("payload is not an object")
    except Exception as e:
        sys.stderr.write("BLOCKED: the guard could not parse the hook payload (%s)\n" % type(e).__name__)
        sys.stderr.write("Alternative: retry the call; if it keeps failing, the guard itself needs fixing\n")
        return 2
    tool_input = payload.get("tool_input")
    cmd = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
    if not isinstance(cmd, str) or not cmd:
        return 0
    v = judge(cmd, bool(payload.get("agent_id")))
    if v is None:
        return 0
    kind, r = v
    if kind == "block":
        sys.stderr.write("BLOCKED: %s\nAlternative: %s\n" % (r["reason"], r["alternative"]))
        return 2
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": "%s Alternative: %s" % (r["reason"], r["alternative"]),
    }}))
    return 0


sys.exit(main())
'''

# JavaScript flavour of the same engine. opencode has no "ask" and no agent_id, so only
# the rules that are not subagent_only are emitted and every verdict is a block.
ENGINE_JS = r'''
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
'''


def expand(spec: dict, text: str) -> str:
    for name, body in spec.get("macros", {}).items():
        text = text.replace(f"<<{name}>>", body)
    return text


def rules_for(spec: dict, repo_key: str) -> list[dict]:
    out = []
    for rule in spec["rules"]:
        repos = rule.get("repos")
        if repos is None or repo_key in repos:
            rule = dict(rule, pattern=expand(spec, rule["pattern"]))
            if rule.get("exempt"):
                rule["exempt"] = expand(spec, rule["exempt"])
            out.append(rule)
    return out


def engine_py(spec: dict, repo_key: str, *, block_asks: bool) -> str:
    rules = [
        {k: v for k, v in r.items() if k not in ("//", "repos", "exempt_reason")}
        for r in rules_for(spec, repo_key)
    ]
    if block_asks:
        for rule in rules:
            if rule.get("decision") == "ask":
                rule["decision"] = "block"
                rule["alternative"] = rule["alternative"].replace(
                    "approve this prompt", "hand it back to the main session, which needs the user's go-ahead"
                )
    return (
        ENGINE_PY.replace("__RULES__", json.dumps(rules, indent=1))
        .replace("__ALWAYS_ALLOW__", expand(spec, spec["always_allow"]["pattern"]))
        .strip("\n")
    )


def render_bash(spec: dict, repo_key: str, *, block_asks: bool = False) -> str:
    banner = BANNER
    if block_asks:
        banner = CODEX_BANNER
        description = [
            "# Codex PreToolUse:Bash — blocks destructive cluster operations and the",
            "# subagent writes that Claude Code sends to the owner for approval.",
            "# Codex fails open on ask decisions, so these rules return exit 2 and stderr.",
        ]
    else:
        description = [
            "# PreToolUse:Bash — blocks destructive cluster operations that bypass GitOps or",
            "# the sanctioned mise tasks, and asks the owner before a subagent runs a write task",
            "# or a git write. The judging is the python engine below; this wrapper is the",
            "# fail-closed handling.",
        ]
    lines = [
        "#!/usr/bin/env bash",
        banner,
        "#",
        *description,
        "",
        "set -uo pipefail",
        "",
        "INPUT=$(cat)",
        "",
        "# agent_id is present in the PreToolUse payload ONLY when the hook fires inside a",
        "# subagent; the engine reads it. agent_type is NOT a substitute: it is also set on a",
        "# main thread launched with --agent. The field ships in the binary's hook schema but",
        "# is not in the public docs, so if a subagent rule ever stops firing, check that this",
        "# field still exists before anything else.",
        "# read -d '' rather than $(cat <<EOF): bash 3.2 mis-parses a heredoc inside $( ).",
        "read -r -d '' GUARD_PY <<'GUARD_PY_EOF' || true",
        engine_py(spec, repo_key, block_asks=block_asks),
        "GUARD_PY_EOF",
        "",
        "# Fail closed: a missing python3, a crash or an unparseable",
        "# payload must not wave the call through. rc 0 allows (stdout may carry an ask",
        "# decision), rc 2 blocks with the engine's own stderr; anything else blocks here.",
        'printf \'%s\' "$INPUT" | python3 -c "$GUARD_PY"',
        "rc=$?",
        'if [ "$rc" -eq 0 ] || [ "$rc" -eq 2 ]; then',
        '    exit "$rc"',
        "fi",
        'echo "BLOCKED: the guard could not evaluate this command (python3 exited $rc)" >&2',
        'echo "Alternative: retry; if it keeps failing, python3 or the guard itself needs fixing" >&2',
        "exit 2",
        "",
    ]
    return "\n".join(lines)


def js_regex(pattern: str) -> str:
    return f"new RegExp({json.dumps(pattern)})"


def render_js(spec: dict, repo_key: str) -> str:
    entries = []
    for rule in rules_for(spec, repo_key):
        # subagent_only rules are deliberately NOT emitted here. They depend on the
        # PreToolUse agent_id field, which is Claude Code's; opencode's tool.execute.before
        # has no equivalent, so emitting them would block every call including hermes'
        # own — the opposite of the intent. They are "ask" decisions, which opencode's
        # plugin API cannot express either (a hook can only throw, which is a block).
        if rule.get("subagent_only"):
            continue
        entries.append(
            "  {\n"
            + f"    id: {json.dumps(rule['id'])},\n"
            + f"    pattern: {js_regex(rule['pattern'])},\n"
            + (f"    on: {json.dumps(rule['on'])},\n" if rule.get("on") else "")
            + (f"    exempt: {js_regex(rule['exempt'])},\n" if rule.get("exempt") else "")
            + (f"    exemptEnv: {json.dumps(rule['exempt_env'])},\n" if rule.get("exempt_env") else "")
            + f"    reason: {json.dumps(rule['reason'])},\n"
            + f"    alternative: {json.dumps(rule['alternative'])},\n"
            + "  },"
        )

    return f"""// {BANNER.replace(chr(10) + "# ", chr(10) + "// ").lstrip("# ")}
//
// opencode counterpart to .claude/hooks/guard-destructive.sh. Both are generated from
// the same rule table and run the same cases, so the two cannot drift apart.

const RULES = [
{chr(10).join(entries)}
]

const ALWAYS_ALLOW = {js_regex(expand(spec, spec["always_allow"]["pattern"]))}
{ENGINE_JS}"""


def run_bash_case(guard: Path, cmd: str, sub: bool) -> str:
    payload = {"tool_name": "Bash", "tool_input": {"command": cmd}}
    if sub:
        payload["agent_id"] = "case-agent"
    p = subprocess.run(["bash", str(guard)], input=json.dumps(payload), capture_output=True, text=True)
    if p.returncode == 2:
        return "block" if p.stderr.strip() else "rc=2 without stderr"
    if p.returncode == 0:
        if p.stdout.strip():
            out = json.loads(p.stdout)
            return out["hookSpecificOutput"]["permissionDecision"]
        return "allow"
    return f"rc={p.returncode}"


JS_RUNNER = """
import { readFileSync } from "node:fs"
const [plugin, casesFile] = process.argv.slice(2)
const { default: guard } = await import(plugin)
const hooks = await guard.server()
let before
await guard.setup({ tool: { hook(name, run) {
  if (name !== "execute.before" || before) throw new Error("Unexpected guard registration")
  before = run
} } })
if (!before) throw new Error("Guard did not register")
const cases = JSON.parse(readFileSync(casesFile, "utf8"))
async function result(run) {
  try {
    await run()
    return "allow"
  } catch (e) {
    if (!e.message.startsWith("BLOCKED:")) throw e
    return "block"
  }
}
const out = []
for (const c of cases) {
  const input = { command: c.command }
  const v1 = await result(() => hooks["tool.execute.before"]({ tool: "bash" }, { args: input }))
  const v2 = await result(() => before({ tool: "shell", input }))
  if (v1 !== v2) throw new Error("V1 and V2 guard verdicts differ")
  out.push(v2)
}
if (await result(() => before({ tool: "shell", input: {} })) !== "block") throw new Error("Missing command was allowed")
console.log(JSON.stringify(out))
"""


def run_cases(spec: dict, repo_key: str, cases_doc: dict) -> int:
    """Run guard-cases.json against both bash variants and, if node exists, the JS."""
    if repo_key not in cases_doc.get("repos", [repo_key]):
        return 0
    cases = cases_doc["cases"]
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for name, block_asks in (("bash", False), ("Codex", True)):
                guard = Path(tmp) / f"{name}-guard.sh"
                guard.write_text(render_bash(spec, repo_key, block_asks=block_asks))
                got = list(pool.map(lambda c: run_bash_case(guard, c["command"], c.get("subagent", False)), cases))
                for c, g in zip(cases, got):
                    want = "block" if block_asks and c["expect"] == "ask" else c["expect"]
                    if g != want:
                        failures.append(f"{name} guard: expected {want}, got {g}: {c['command']!r} (subagent={c.get('subagent', False)})")

        # Stop in time: a judge that hangs must block before Claude Code's 5 second limit.
        guard = Path(tmp) / "slow-guard.sh"
        guard.write_text(render_bash(spec, repo_key).replace("signal.alarm(3)\n", "signal.alarm(3)\n    while True: pass\n"))
        try:
            slow = subprocess.run(["bash", str(guard)], input="{}", capture_output=True, text=True, timeout=5).returncode
        except subprocess.TimeoutExpired:
            slow = "no answer in 5 seconds"
        if slow != 2:
            failures.append(f"bash guard: a judge that hangs must block, got {slow}")

        # Fail closed: a payload that does not parse, or a missing python3, must block,
        # not wave the call through.
        guard = Path(tmp) / "bash-guard.sh"
        garbage = subprocess.run(["bash", str(guard)], input="kubectl {not json", capture_output=True, text=True)
        if garbage.returncode != 2:
            failures.append(f"bash guard: an unparseable payload must block (rc 2), got rc {garbage.returncode}")
        bindir = Path(tmp) / "bin"
        bindir.mkdir()
        (bindir / "cat").symlink_to(shutil.which("cat"))
        nopy = subprocess.run(
            [shutil.which("bash"), str(guard)],
            input=json.dumps({"tool_input": {"command": "kubectl get pods"}}),
            capture_output=True,
            text=True,
            env={"PATH": str(bindir)},
        )
        if nopy.returncode != 2:
            failures.append(f"bash guard: a missing python3 must block (rc 2), got rc {nopy.returncode}")

        node = shutil.which("node")
        js_n = 0
        if node:
            plugin = Path(tmp) / "guard-destructive.mjs"
            plugin.write_text(render_js(spec, repo_key))
            runner = Path(tmp) / "runner.mjs"
            runner.write_text(JS_RUNNER)
            # opencode has no ask and no agent_id, so cases that expect an ask are skipped there,
            # and so are cases marked "bash_only" (a subagent_only rule that blocks).
            js_cases = [c for c in cases if c["expect"] != "ask" and not c.get("bash_only")]
            cfile = Path(tmp) / "cases.json"
            cfile.write_text(json.dumps(js_cases))
            p = subprocess.run([node, str(runner), str(plugin), str(cfile)], capture_output=True, text=True)
            if p.returncode != 0:
                failures.append(f"js guard: node failed: {p.stderr.strip()[:300]}")
            else:
                for c, g in zip(js_cases, json.loads(p.stdout)):
                    if g != c["expect"]:
                        failures.append(f"js guard: expected {c['expect']}, got {g}: {c['command']!r}")
                js_n = len(js_cases)
        else:
            print("note: node not found, the opencode guard was not run against the cases", file=sys.stderr)

    if failures:
        print(f"guard-cases.json: {len(failures)} failure(s)", file=sys.stderr)
        for f in failures:
            print("  " + f, file=sys.stderr)
        return 1
    print(f"guard-cases.json: {len(cases)} cases pass each on the bash and Codex guards"
          + (f", {js_n} on the JS guard" if node else ""))
    return 0


def emit(path: Path, content: str, check: bool, executable: bool) -> bool:
    """Write content, or in check mode report whether it already matches. True == drift."""
    existing = path.read_text() if path.exists() else None
    if existing == content:
        return False
    if check:
        rel = path
        print(f"DRIFT: {rel} does not match guard-rules.json", file=sys.stderr)
        for line in difflib.unified_diff(
            (existing or "").splitlines(keepends=True),
            content.splitlines(keepends=True),
            fromfile=f"{rel} (on disk)",
            tofile=f"{rel} (generated)",
        ):
            sys.stderr.write(line)
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    if executable:
        path.chmod(0o755)
    print(f"wrote {path}")
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo-root", default=None, help="output repo root (default: this repo)")
    ap.add_argument("--codex", type=Path, metavar="FILE", help="also write the Codex guard to FILE, or check it")
    ap.add_argument("--check", action="store_true", help="fail on drift instead of rewriting, and run guard-cases.json")
    args = ap.parse_args()

    here = Path(__file__).resolve().parent
    default_root = here.parents[1]
    root = Path(args.repo_root).resolve() if args.repo_root else default_root

    spec = json.loads((here / "guard-rules.json").read_text())

    key_file = here / "guard-repo"
    if key_file.exists():
        repo_key = key_file.read_text().strip()
    else:
        print(f"error: {key_file} is missing — it names which repo's rules to emit", file=sys.stderr)
        return 2

    known = {r for rule in spec["rules"] for r in rule.get("repos", [])}
    if known and repo_key not in known:
        print(f"error: unknown repo key {repo_key!r}; guard-rules.json knows {sorted(known)}", file=sys.stderr)
        return 2

    drift = emit(root / ".claude/hooks/guard-destructive.sh", render_bash(spec, repo_key), args.check, True)
    opencode = root / ".opencode/plugins"
    if opencode.is_dir():
        drift |= emit(opencode / "guard-destructive.js", render_js(spec, repo_key), args.check, False)
    if args.codex:
        drift |= emit(args.codex, render_bash(spec, repo_key, block_asks=True), args.check, True)

    if drift:
        generator = here.relative_to(default_root) / "gen-guards.py"
        rules = generator.with_name("guard-rules.json")
        print(
            f"\nThe guards are generated. Edit {rules}, then run:\n"
            f"    python3 {generator}",
            file=sys.stderr,
        )
        return 1

    cases_file = here / "guard-cases.json"
    if args.check and cases_file.exists():
        return run_cases(spec, repo_key, json.loads(cases_file.read_text()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
