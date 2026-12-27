#!/usr/bin/env python3
"""Generate the destructive-command guards from guard-rules.json.

Claude Code and Codex share the bash hook and embedded Python engine. OpenCode uses
JavaScript. All three use guard-rules.json. The Codex guard is installed from dotfiles;
--codex writes it there.
Use --check to detect drift and run guard-cases.json against the generated guards.

How a command is judged (identical in both runtimes):
  1. Join backslash-newline continuations and drop # comments.
  2. Heredocs: the body is data and is dropped, unless the heredoc feeds bash/sh/zsh,
     where the body is a script that runs. With an unquoted tag, bash still runs the
     $( ) and backticks in the body, so those are checked too.
  3. Split into simple commands at ; && || | & ( ) and newline, masking quoted text.
     $( ), backticks, <( ) and >( ) are checked as commands of their own, and the
     command around them is checked whole, with the substitution masked.
  4. Strip leading VAR=val assignments and wrapper words (sudo, env, exec, xargs, time,
     watch, ...). The next word is the command; rules match from there with ^, both as
     typed and with quotes and backslashes removed. Words only known when it runs
     ($VAR, a masked substitution) are left out of the second form.
  5. bash|sh|zsh -c '...', eval '...' and mise exec|x re-check the command they run.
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
import json, re, sys

RULES = json.loads(r"""__RULES__""")
ALWAYS_ALLOW = re.compile(r"""__ALWAYS_ALLOW__""")

SENT = "\x00"
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
HEREDOC = re.compile(r"""<<-?[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|(\\?)([^\s'"\\<>;&|()`$]+))""")
SHELL_BEFORE = re.compile(r"(?:^|[\s;&|(])(?:bash|sh|zsh|dash|ksh)(?:\s+-\S+)*\s*$")
SHELL_C = re.compile(r"""^(?:bash|sh|zsh|dash|ksh)\b(?:\s+-\S+)*?\s+-[a-zA-Z]*c\s+(?:'([^']*)'|"((?:[^"\\]|\\.)*)"|(\S+))""")
EVAL = re.compile(r"^eval\s+(.+)$", re.S)
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "time", "command", "builtin", "exec", "nohup"}
UNKNOWN = re.compile(r"[<>]?_{3,}|\$\w+|\$\{[^}]*\}")
WRAPPERS = {"sudo": "ugpCDRTU", "env": "uCS", "xargs": "nPLIdEsa", "watch": "nd", "nice": "n", "timeout": "ks"}


def close_quote(cmd, i):
    ansi = i > 0 and cmd[i - 1] == "$"
    j = i + 1
    while j < len(cmd) and cmd[j] != "'":
        j += 2 if ansi and cmd[j] == "\\" else 1
    return min(j + 1, len(cmd))


def clean(cmd):
    """Join continued lines, drop comments and take out heredocs. Returns the text and
    the heredoc text that still runs."""
    n = len(cmd)
    out, runs, waiting = [], [], []
    stack = ["n"]
    i = 0
    while i < n:
        c = cmd[i]
        ctx = stack[-1]
        if c == "\\":
            if cmd[i + 1 : i + 2] != "\n":
                out.append(cmd[i : i + 2])
            i += 2
            continue
        if c == '"':
            stack.pop() if ctx == "d" else stack.append("d")
        elif c == "$" and cmd[i + 1 : i + 2] == "(":
            stack.append("p")
            out.append("$(")
            i += 2
            continue
        elif c == "`":
            stack.pop() if ctx == "bt" else stack.append("bt")
        elif ctx == "d":
            pass
        elif c == "'":
            j = close_quote(cmd, i)
            out.append(cmd[i:j])
            i = j
            continue
        elif c == "(":
            stack.append("p")
        elif c == ")":
            if ctx == "p":
                stack.pop()
        elif c == "#" and (not out or out[-1][-1] in " \t\n;&|(`"):
            while i < n and cmd[i] != "\n" and not (ctx == "bt" and cmd[i] == "`"):
                i += 1
            continue
        elif cmd.startswith("<<<", i):
            out.append("<<<")
            i += 3
            continue
        elif c == "<" and HEREDOC.match(cmd, i):
            m = HEREDOC.match(cmd, i)
            line = "".join(out).rsplit("\n", 1)[-1]
            tag = m.group(1) or m.group(2) or m.group(4)
            waiting.append((tag, m.group(4) is None or m.group(3) != "", SHELL_BEFORE.search(line) is not None))
            out.append(m.group(0))
            i = m.end()
            continue
        elif c == "\n":
            for tag, quoted, feeds_shell in waiting:
                lines = cmd[i + 1 :].split("\n")
                end = next((k for k, x in enumerate(lines) if x.strip() == tag), None)
                if end is None:
                    break
                body = "\n".join(lines[:end])
                if feeds_shell:
                    runs.append(body)
                if not quoted:
                    runs.append(': "' + body.replace('"', "") + '"')
                i += len("\n".join(lines[: end + 1])) + 1
            waiting = []
            c = "\n"
        out.append(c)
        i += 1
    return "".join(out), runs


def scan(cmd):
    """Return the text with quoted parts masked and command breaks as SENT, plus the
    (start, end, depth) of every command substitution."""
    n = len(cmd)
    b = []
    spans, opened = [], []
    stack = ["n"]
    i = 0

    def push(ctx, start):
        stack.append(ctx)
        opened.append(start)

    def pop(end):
        stack.pop()
        start = opened.pop()
        if start is not None:
            spans.append((start, end, sum(x is not None for x in opened)))

    while i < n:
        c = cmd[i]
        ctx = stack[-1]
        if c == "$" and cmd[i + 1 : i + 2] == "(":
            push("p", i)
            b.append(SENT + SENT)
            i += 2
        elif c == "`":
            pop(i) if ctx == "bt" else push("bt", i)
            b.append(SENT)
            i += 1
        elif c == '"':
            pop(i) if ctx == "d" else push("d", None)
            b.append(c)
            i += 1
        elif c == "\\":
            b.append("_" * len(cmd[i : i + 2]) if ctx == "d" else cmd[i : i + 2])
            i += 2
        elif ctx == "d":
            b.append("_")
            i += 1
        elif c == "'":
            j = close_quote(cmd, i)
            b.append("'" + "_" * (j - i - 2) + "'" if j - i > 1 else "'")
            i = j
        elif c == "(":
            push("p", i if i > 0 and cmd[i - 1] in "<>" else None)
            b.append(SENT)
            i += 1
        elif c == ")":
            if ctx == "p":
                pop(i)
            b.append(SENT)
            i += 1
        elif c in ";|\n":
            b.append(SENT)
            i += 1
        elif c == "&":
            b.append(c if (i > 0 and cmd[i - 1] in "<>") or cmd[i + 1 : i + 2] == ">" else SENT)
            i += 1
        else:
            b.append(c)
            i += 1
    return "".join(b), spans


def segments(cmd):
    """Split into simple commands. A command with a substitution in it is returned both
    split at the substitution and whole, with the substitution masked."""
    bs, spans = scan(cmd)
    out = []
    for depth in range(max((d for _, _, d in spans), default=-1) + 2):
        b, o = bs, cmd
        for s, e, d in spans:
            if d == depth:
                mask = "_" * (e + 1 - s)
                b = b[:s] + mask + b[e + 1 :]
                o = o[:s] + mask + o[e + 1 :]
        start = 0
        for i, ch in enumerate(b + SENT):
            if ch == SENT:
                if i > start and (b[start:i], o[start:i]) not in out:
                    out.append((b[start:i], o[start:i]))
                start = i + 1
    return out


def plain_word(w):
    return re.sub(r"[\\'\"]", "", w)


def base(w):
    return w.rsplit("/", 1)[-1] if "/" in w else w


def prepare(bseg, oseg):
    toks = [(m.start(), m.end()) for m in re.finditer(r"\S+", bseg)]
    assigns = []
    k = 0
    while k < len(toks):
        s, e = toks[k]
        if ASSIGN.match(bseg[s:e]):
            assigns.append(plain_word(oseg[s:e]))
            k += 1
            continue
        w = base(plain_word(oseg[s:e]))
        if w in KEYWORDS:
            k += 1
            continue
        if w in WRAPPERS:
            takes = WRAPPERS[w]
            k += 1
            while k < len(toks):
                t = plain_word(oseg[toks[k][0] : toks[k][1]])
                if t == "--":
                    k += 1
                    break
                if not t.startswith("-"):
                    break
                k += 1
                if len(t) == 2 and t[1] in takes and k < len(toks):
                    k += 1
            if w == "timeout" and k < len(toks):
                k += 1
            continue
        break
    if k >= len(toks):
        return None
    s, e = toks[k]
    word = base(plain_word(oseg[s:e]))
    cmd_b = (word + bseg[e:]).strip()
    cmd_o = (word + oseg[e:]).strip()
    words = [re.sub(r"\s", "_", plain_word(cmd_o[m.start() : m.end()].replace("$'", "'")))
             for m in re.finditer(r"\S+", cmd_b)]
    words = " ".join(w for w in words if not UNKNOWN.fullmatch(w))
    return cmd_b, cmd_o, re.sub(r"['\"]", "", cmd_o), words, assigns


def mise_exec(cmd_b, cmd_o):
    """The command that `mise exec` or `mise x` runs."""
    at = [m.start() for m in re.finditer(r"\S+", cmd_b)]
    words = [plain_word(cmd_o[m.start() : m.end()]) for m in re.finditer(r"\S+", cmd_b)]
    if words[:1] != ["mise"]:
        return []
    k = 1
    while k < len(words) and words[k] not in ("exec", "x"):
        if not words[k].startswith("-") and not words[k - 1].startswith("-"):
            return []
        k += 1
    for j in range(k + 1, len(words)):
        if words[j] == "--":
            return [cmd_o[at[j + 1] :]] if j + 1 < len(words) else []
        m = re.match(r"(?:--command|-c)(?:=|\s+|(?=['\"]))", cmd_o[at[j] :])
        if m:
            return shell_bodies("bash -c " + cmd_o[at[j] + m.end() :])
    return []


def shell_bodies(cmd_o):
    m = SHELL_C.match(cmd_o)
    if m:
        if m.group(1) is not None:
            return [m.group(1)]
        if m.group(2) is not None:
            return [m.group(2).replace('\\"', '"')]
        return [m.group(3)]
    m = EVAL.match(cmd_o)
    if m:
        body = m.group(1).strip()
        if len(body) >= 2 and body[0] == body[-1] and body[0] in "'\"":
            body = body[1:-1]
        return [body]
    return []


def judge(cmd, sub, depth=0):
    """Return None (allow), ("ask", rule) or ("block", rule). A block outranks an ask."""
    verdict = None
    text, runs = clean(cmd)
    preps = [p for p in (prepare(*seg) for seg in segments(text)) if p]
    if depth < 3:
        for body in runs + [x for p in preps for x in shell_bodies(p[1]) + mise_exec(p[0], p[1])]:
            v = judge(body, sub, depth + 1)
            if v and v[0] == "block":
                return v
            verdict = verdict or v
    for cmd_b, cmd_o, plain, words, assigns in preps:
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
  const v2 = await result(() => before({ tool: "bash", input }))
  if (v1 !== v2) throw new Error("V1 and V2 guard verdicts differ")
  out.push(v2)
}
if (await result(() => before({ tool: "bash", input: {} })) !== "block") throw new Error("Missing command was allowed")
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
