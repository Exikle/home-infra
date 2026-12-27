#!/usr/bin/env bash
# GENERATED FILE — do not edit here.
# Source:     .claude/hooks/guard-rules.json
# Regenerate: python3 .claude/hooks/gen-guards.py
# Verified:   python3 .claude/hooks/gen-guards.py --check   (runs in pre-commit)
#
# PreToolUse:Bash — blocks destructive cluster operations that bypass GitOps or
# the sanctioned mise tasks, and asks the owner before a subagent runs a write task
# or a git write. The judging is the python engine below; this wrapper is the
# fail-closed handling.

set -uo pipefail

INPUT=$(cat)

# agent_id is present in the PreToolUse payload ONLY when the hook fires inside a
# subagent; the engine reads it. agent_type is NOT a substitute: it is also set on a
# main thread launched with --agent. The field ships in the binary's hook schema but
# is not in the public docs, so if a subagent rule ever stops firing, check that this
# field still exists before anything else.
# read -d '' rather than $(cat <<EOF): bash 3.2 mis-parses a heredoc inside $( ).
read -r -d '' GUARD_PY <<'GUARD_PY_EOF' || true
import json, re, signal, sys

RULES = json.loads(r"""[
 {
  "id": "kubectl-mutation",
  "pattern": "^(?:kubectl|kubecolor)(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+(?:apply|patch|replace|create|edit|scale|drain|set|label|annotate)\\b",
  "reason": "Direct kubectl writes bypass GitOps",
  "alternative": "Apply through the apply-ks task of the cluster: 'mise run //kube/clusters/<cluster>:apply-ks <ns> <ks>'. cordon, uncordon and rollout are not blocked."
 },
 {
  "id": "kubectl-delete-critical",
  "pattern": "^(?:kubectl|kubecolor)(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+delete\\b(?=.*(?:\\s-[fkR]\\b|\\s--(?:all|filename|kustomize|recursive)(?=[\\s=]|$)|\\s(?:ns|namespaces?|pvcs?|pvs?|persistentvolumes?|persistentvolumeclaims?|nodes?|no|deploy|deployments?|ds|daemonsets?|sts|statefulsets?|secrets?|crds?|customresourcedefinitions?|clusters?|helmreleases?|hr|kustomizations?|ks|ocirepositor(?:y|ies)|gitrepositor(?:y|ies)|gateways?|httproutes?|clusterroles?|all)(?=[\\s,/]|$)))",
  "exempt_env": "I_HAVE_A_KOPIUR_SNAPSHOT",
  "reason": "Deleting a critical Kubernetes resource",
  "alternative": "Confirm with the user before deleting cluster resources. If this is a planned PVC recreation with a verified snapshot, prefix the command with I_HAVE_A_KOPIUR_SNAPSHOT=1 (see .agents/skills/recreate-pvc); on Frostlink use 'mise run //kube/clusters/frostlink:restore-pvc' instead"
 },
 {
  "id": "helm-mutation",
  "pattern": "^helm(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+(?:install|upgrade|uninstall|delete|rollback)\\b",
  "reason": "Direct helm mutations are not allowed \u2014 config lives in HelmRelease manifests",
  "alternative": "Edit the HelmRelease values and apply via Flux"
 },
 {
  "id": "helmfile-mutation",
  "pattern": "^helmfile\\b.*\\s(?:sync|apply|destroy|delete)(?=\\s|$)",
  "reason": "helmfile sync/apply/destroy/delete changes a live cluster outside GitOps",
  "alternative": "Use the bootstrap tasks ('mise run //kube/clusters/frostlink/bootstrap:phase1' and the rebuild order in oci-rebuild.md), with the user watching"
 },
 {
  "id": "flux-destructive",
  "pattern": "^flux(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+(?:delete|uninstall)\\b",
  "reason": "Destructive flux operation",
  "alternative": "Confirm with the user before deleting Flux resources"
 },
 {
  "id": "tofu-mutation",
  "pattern": "^(?:tofu|terraform)(?:\\s+-\\S+)*\\s+(?:apply|destroy|import|state)\\b",
  "reason": "A bare tofu/terraform write skips the repo's task wrapper, which sets the workspace, credentials and the import-first check",
  "alternative": "Use the mise tasks: 'mise run //terraform:plan', and with the user's go-ahead 'mise run --yes //terraform:apply'"
 },
 {
  "id": "talosctl-patch-machineconfig",
  "pattern": "^talosctl\\b.*\\spatch\\s+(?:machineconfig|mc)\\b",
  "reason": "talosctl patch machineconfig duplicates array fields (machine.files etc.) and can brick the node",
  "alternative": "Artemis: 'mise run //kube/clusters/artemis/talos:apply-node <node>' or talosctl apply-config --file for full config replacement. Frostlink: a minimal DELTA patch file, or 'talosctl apply-config --file' \u2014 never pass kube/clusters/frostlink/talos/patches/controlplane.yaml, it is a gen-time patch and will strand the node"
 },
 {
  "id": "talosctl-reset",
  "pattern": "^talosctl\\b.*\\s(?:reset|wipe)\\b",
  "reason": "talosctl reset/wipe is destructive and irreversible",
  "alternative": "Confirm explicitly with the user before proceeding"
 },
 {
  "id": "talosctl-single-node-outage",
  "pattern": "^talosctl\\b(?!(?:\\s+(?:-[nec]|--(?:nodes|endpoints|context|cluster|talosconfig|siderov1-keys-dir))(?:=\\S*|\\s+[^-\\s]\\S*))*\\s+(?:get|read|list|ls|logs|dmesg|events|version|health|containers|stats|processes|mounts|memory|disks|time|inspect)(?=\\s|$)).*\\s(?:upgrade|upgrade-k8s|reboot|shutdown)\\b",
  "exempt": "(?:--context[ =]artemis(?:\\s|$)|kube/clusters/artemis/talosconfig)",
  "reason": "Frostlink is a single node \u2014 talosctl upgrade/reboot/shutdown is a FULL cluster outage with nothing to fail over to. This command does not select Artemis, so it may target Frostlink",
  "alternative": "Frostlink: 'mise run //kube/clusters/frostlink/talos:upgrade <version>' (it resolves the schematic first), and only with the user watching. Artemis: 'mise run //kube/clusters/artemis/talos:upgrade-node <node>', or select Artemis in the command (--context artemis or its talosconfig path)"
 },
 {
  "id": "rm-sensitive-path",
  "on": "plain",
  "pattern": "^rm\\b(?=.*\\s(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)(?:\\s|$))(?=.*\\s(?:(?:~|\\$HOME|\\$\\{HOME\\})(?:/\\S*)?|/|/\\*|/(?:etc|var|usr|bin|sbin|lib|lib64|boot|root|opt)(?:/\\S*)?|/home(?:/[^/\\s]+(?:/[^/\\s]+)?)?/?|\\.\\.?/?)(?:\\s|$))",
  "reason": "Recursive delete on a sensitive path",
  "alternative": "Confirm the exact path with the user before deleting. A path below /home/<user>/<dir>, such as a worktree, is not blocked"
 },
 {
  "id": "mv-over-managed-dotfile",
  "on": "plain",
  "pattern": "^mv\\b.*\\s(?:~|\\$HOME|/home/[A-Za-z][\\w.-]*)/(?:\\.claude|\\.config|\\.agents|\\.local/bin)/\\S*$",
  "reason": "mv into ~/.claude, ~/.config, ~/.agents or ~/.local/bin REPLACES a mise-managed symlink with a regular file, silently unlinking it from ~/.dotfiles \u2014 edits then stop reaching the repo",
  "alternative": "Use `cp` instead of `mv`, which writes through the symlink and keeps it intact"
 },
 {
  "id": "mise-write-task-subagent",
  "subagent_only": true,
  "decision": "ask",
  "on": "plain",
  "pattern": "^mise\\b(?=[\\s\\S]*(?:(?<![\\w/.-])(?:apply-ks|delete-ks|suspend-ks|resume-ks|sync-flux|restore-pvc|release-snapshot|reclaim-pv|reset-hr|unstick-hr|snapshot-pvc|toggle-kopiur|prune-pods|test-ks|land|apply-node|reboot-node|reset-node|shutdown-node|upgrade-node|upgrade-k8s|upgrade|patch-node|phase1|phase2|tailnet|towonel-invite|ucg-authkey|scale-workload)(?![\\w-])|//(?:terraform|ansible):(?:apply|import|run|ucg-authkey)(?![\\w-])|//nix:install(?![\\w-])|bootstrap:(?!(?:api-ready|node-list|nodes-ready|talos-endpoint)(?![\\w-]))|(?:\\s(?:run|r)(?:\\s+-\\S+(?:\\s+[^-\\s]\\S*)?)*|bootstrap/?)\\s+:?(?:apply|apps|base|cluster|cni|config|k8s|nodes|seed|tailnet-join|zpool)(?![\\w:-])|\\s(?:--yes|-y)(?=\\s|$)))",
  "reason": "A subagent is about to run a mise task that writes: it can change a live cluster, a host or the cloud. The safety is the procedure around the task (suspend root and target, watch, wait for confirmation, resume in order), and a subagent skips all of it. The owner has to allow each one.",
  "alternative": "Validate offline instead ('mise run //kube/clusters/<cluster>:render-ks <ns> <ks>'), or read live state with diff-ks. If the write is wanted, approve this prompt."
 },
 {
  "id": "kubectl-write-subagent",
  "subagent_only": true,
  "pattern": "^(?:kubectl|kubecolor)(?:\\s+-[\\w-]+(?:=\\S*)?(?:\\s+[^-\\s]\\S*)?)*\\s+(?:rollout\\s+(?:restart|undo|pause|resume)|exec)\\b",
  "reason": "A subagent is about to change a live cluster with kubectl rollout restart/undo/pause/resume, or with kubectl exec. exec cannot be split into read and write (a shell or psql can write anything), so every kubectl exec is blocked for subagents. rollout status and rollout history are read-only and stay allowed.",
  "alternative": "Read state with kubectl get/describe/logs or the k8s MCP tools. Report the change you want and let the main thread run it, or change the manifest and apply it through the apply-ks task."
 },
 {
  "id": "git-write-subagent",
  "subagent_only": true,
  "decision": "ask",
  "pattern": "^git(?:\\s+-[cC]\\s+\\S+|\\s+--(?:git-dir|work-tree|namespace)(?:=\\S+|\\s+\\S+)|\\s+-(?!(?:[cC]|-(?:git-dir|work-tree|namespace))\\s)\\S+)*\\s+(?:add|commit|push|rebase|merge|reset|checkout|switch|restore|stash(?!\\s+(?:list|show)\\b)|cherry-pick|revert|am|apply|branch\\s+-[dDmM]|tag\\s+(?:-[adfsu]\\S*|[^-\\s]\\S*)|update-ref)\\b",
  "reason": "A subagent is about to write to git history or the working tree (stage, commit, push, rebase, merge, reset, checkout, stash, cherry-pick, branch delete). The owner has to allow each one. This is a PreToolUse hook, so it holds under every permission mode.",
  "alternative": "Leave the working tree dirty and report what you changed, or approve this prompt. Read-only git (status, log, diff, show, worktree) is unaffected."
 }
]""")
ALWAYS_ALLOW = re.compile(r"""^(?:kubectl|kubecolor|helm|helmfile|flux|talosctl|tofu|terraform|git)\b(?=.*\s--dry-run(?:=(?:client|server))?(?:\s|$))""")

ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
HEREDOC = re.compile(r"""<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|(\\?)([^\s'"\\<>;&|()`$]+))""")
BRACE = re.compile(r"\$\{[!#]?\w*(?:\[[^\]]*\])?([%#/]?)", re.A)
SHELL = r"(?:bash|sh|zsh|dash|ksh)"
SHELL_OPTS = r"(?:\s+[-+]\w*o\s+\w+|\s+[-+]\S+)"
QUOTED = r"""(?:'([^']*)'|"((?:[^"\\]|\\.)*)"|(\S+))"""
SHELL_STDIN = re.compile(rf"(?:^|[\s/]){SHELL}{SHELL_OPTS}*?(?:\s+-s(?:\s.*)?|\s+-)?(?:\s*\d*[<>]+&?\s*[^\s<>]+)*\s*$", re.S)
SHELL_C = re.compile(rf"^{SHELL}\b{SHELL_OPTS}*?\s+-[a-zA-Z]*c\s+{QUOTED}")
SHELL_STRING = re.compile(rf"^{SHELL}\b[^'\"]*?<<<\s*{QUOTED}")
EVAL = re.compile(r"^eval\s+(.+)$", re.S)
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}"}
UNKNOWN = re.compile(r"[<>]?_{3,}|\$\w+|\$\{.*\}", re.A)
REDIRECT = re.compile(r"(?:\d*|&)[<>]+[&|]?(.*)", re.S)
WRAPPERS = {"sudo": "ugpCDRTU", "env": "uCS", "xargs": "nPLIdEsa", "watch": "nd", "nice": "n", "timeout": "ks",
            "time": "fo", "command": "", "builtin": "", "exec": "a", "nohup": "", "setsid": "", "stdbuf": "ioe"}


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
    # it does not, "p" is ( ), "a" is (( )).
    frames = [["", ["h"] if heredoc else [], [], [], False]]
    i = 0

    def add(masked, text):
        frames[-1][2].append(masked)
        frames[-1][3].append(text)

    def flush():
        _, stack, b, o, _ = frames[-1]
        if o and "h" not in stack:
            found.append(("".join(b), "".join(o)))
        frames[-1][2], frames[-1][3] = [], []

    def close():
        flush()
        frames.pop()
        add("___", "___")

    while i < n:
        c = cmd[i]
        closes, stack, _, o, arithmetic = frames[-1]
        ctx = stack[-1] if stack else ""
        text = ctx in ("", "p", "a")
        if c == "\\":
            pair = cmd[i : i + 2]
            if pair != "\\\n":
                add(pair if text else "_" * len(pair), pair)
            i += 2
        elif cmd.startswith("$(", i):
            frames.append([")", [], [], [], cmd.startswith("$((", i)])
            i += 2
        elif c == "`":
            if closes == "`":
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
            if not stack and closes == ")":
                close()
            else:
                flush()
                if stack:
                    stack.pop()
            i += 1
        elif c == "#" and (not o or o[-1] in " \t"):
            while i < n and cmd[i] != "\n" and not (closes == "`" and cmd[i] == "`"):
                i += 1
        elif cmd.startswith("<<<", i):
            add("<<<", "<<<")
            i += 3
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
                if any(SHELL_STDIN.search(b) for b, _ in found[first:]):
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
    broken = broken or len(frames) > 1 or any(x != "h" for x in frames[0][1])
    while len(frames) > 1:
        close()
    flush()
    return found, scripts, broken


def plain_word(w):
    return re.sub(r"\s", "_", re.sub(r"\$(?=['\"])|[\\'\"]", "", w))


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
        if w in KEYWORDS or UNKNOWN.fullmatch(plain_word(oseg[s:e])):
            k += 1
            continue
        m = REDIRECT.fullmatch(bseg[s:e])
        if m:
            k += 1 if m.group(1) else 2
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
    words = []
    skip = False
    for m in re.finditer(r"\S+", cmd_b):
        w = plain_word(cmd_o[m.start() : m.end()])
        r = REDIRECT.fullmatch(m.group())
        if skip or r:
            skip = not skip and not r.group(1)
        elif not words or not UNKNOWN.fullmatch(w):
            words.append(w)
        elif words[-1].startswith("-"):
            words.append("$_")
    return cmd_b, cmd_o, re.sub(r"['\"]", "", cmd_o), " ".join(words), tuple(assigns)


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
    m = SHELL_C.match(cmd_o) or SHELL_STRING.match(cmd_o)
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
    found, scripts, broken = split(cmd)
    if broken:
        # bash cannot run this, or it was misread. Check every line on its own as well.
        for line in cmd.split("\n"):
            found.extend(split(line)[0])
    preps = [p for p in (prepare(*seg) for seg in dict.fromkeys(found)) if p]
    if depth < 8:
        for body in scripts + [x for p in preps for x in shell_bodies(p[1]) + mise_exec(p[0], p[1])]:
            v = judge(body, sub, depth + 1)
            if v and v[0] == "block":
                return v
            verdict = verdict or v
    for cmd_b, cmd_o, plain, words, assigns in dict.fromkeys(preps):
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
    # Claude Code lets a call through when its hook times out after 5 seconds. Dying first blocks it.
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
GUARD_PY_EOF

# Fail closed: a missing python3, a crash or an unparseable
# payload must not wave the call through. rc 0 allows (stdout may carry an ask
# decision), rc 2 blocks with the engine's own stderr; anything else blocks here.
printf '%s' "$INPUT" | python3 -c "$GUARD_PY"
rc=$?
if [ "$rc" -eq 0 ] || [ "$rc" -eq 2 ]; then
    exit "$rc"
fi
echo "BLOCKED: the guard could not evaluate this command (python3 exited $rc)" >&2
echo "Alternative: retry; if it keeps failing, python3 or the guard itself needs fixing" >&2
exit 2
