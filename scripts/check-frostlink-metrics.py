#!/usr/bin/env python3
"""Check that the Frostlink store keeps every metric that its rules and badges read.

vmagent drops every metric that is not on the keep list of its first remoteWrite target, and a rule
or badge that reads a dropped metric gives no error. Reads the rendered Frostlink manifests.
Standard library and yq only, because the CI runner image has no YAML module.
Usage: check-frostlink-metrics.py <rendered.yaml>
"""
import json
import re
import subprocess
import sys

NUMBERS = {"inf", "nan"}
# These are keywords only after an operand. Anywhere else, they are metric names.
AFTER_OPERAND = set("and or unless if ifnot default offset limit keep_metric_names".split())
COMPARISONS = {"==", "!=", ">", "<", ">=", "<="}
# vmalert writes these straight to the store, past the keep list.
WRITTEN_BY_VMALERT = {"ALERTS", "ALERTS_FOR_STATE"}


def metrics(expr):
    """Names that an expression reads. An unknown word counts as a metric, so doubt fails the check."""
    strings = r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`[^`]*`)|#[^\n]*'
    expr = re.sub(strings, lambda match: '""' if match[1] else " ", expr)
    before = [word.lower() for word in re.findall(r"([A-Za-z_:][\w:]*)?\s*\{", expr)]
    if "__name__" in expr or any(not word or word in AFTER_OPERAND | NUMBERS | {"bool"} for word in before):
        raise ValueError("has a selector with no plain metric name, which this check cannot read")
    expr = re.sub(r"\{[^}]*\}|\[[^\]]*\]", " ", expr)
    if re.search(r"\\|[^\W\d][\w:]*\.|[^\x00-\x7f]", expr):
        raise ValueError("has a name with a dot, an escape or a special letter, which this check cannot read")
    expr = re.sub(r"(?i)\b(on|ignoring)\s*\([^)]*\)(\s*group_(left|right)(?![\w:])(\s*\([^)]*\))?)?", " ", expr)
    expr = re.sub(r"(?i)\b(by|without)\s*\([^)]*\)", " ", expr)

    names, operand, previous = set(), False, ""
    tokens = re.findall(r'[A-Za-z_:][\w:]*|\d[\w.]*|""|[=!<>]=|\S', expr)
    for token, following in zip(tokens, tokens[1:] + [""]):
        word = token.lower()
        if not re.match(r"[A-Za-z_:]\w*|:", token):
            operand = token[0].isdigit() or token in (")", '""')
        elif following == "(" or (word == "bool" and previous in COMPARISONS):
            operand = False
        elif word in AFTER_OPERAND and operand:
            operand = word == "keep_metric_names"
        else:
            operand = True
            if word not in NUMBERS:
                names.add(token)
        previous = token
    return names


def check(docs, badges):
    """Return the errors for rendered documents and the kromgo badge list."""
    agents = [d for d in docs if d["kind"] == "VMAgent"]
    if len(agents) != 1:
        return [f"expected one VMAgent, found {len(agents)}"]
    rules = agents[0]["spec"]["remoteWrite"][0].get("inlineUrlRelabelConfig", [])
    shape = {**rules[0], "regex": None} if len(rules) == 1 else None
    if shape != {"action": "keep", "sourceLabels": ["__name__"], "regex": None}:
        return ["the first remoteWrite target must have one relabel rule: keep, on __name__"]
    regex = rules[0]["regex"]
    keep = re.compile("|".join(f"(?:{r})" for r in ([regex] if isinstance(regex, str) else regex)))

    readers, written = [], set(WRITTEN_BY_VMALERT)
    for doc in docs:
        if doc["kind"] not in ("VMRule", "PrometheusRule"):
            continue
        for group in doc["spec"].get("groups", []):
            for rule in group.get("rules", []):
                if "record" in rule:
                    written.add(rule["record"])
                name = rule.get("alert") or rule["record"]
                readers.append((f"{doc['metadata']['name']}/{name}", str(rule["expr"])))
    if not readers:
        return ["no rules in the render"]
    if not badges:
        return ["no kromgo badges in the render"]
    readers += [(f"badge {b['id']}", b["query"]) for b in badges]

    errors = []
    for name, expr in readers:
        try:
            missing = {m for m in metrics(expr) - written if not keep.fullmatch(m)}
        except ValueError as error:
            errors.append(f"{name} {error}")
            continue
        errors += [f"{name} reads {m}, which is not on the keep list" for m in sorted(missing)]
    return errors


def yq(expression, text):
    args = ["yq", "-o=json", "-I=0", expression]
    return subprocess.run(args, input=text, capture_output=True, text=True, check=True).stdout


def main():
    with open(sys.argv[1]) as file:
        docs = [json.loads(line) for line in yq("select(.kind != null)", file.read()).splitlines()]
    configs = [d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "kromgo-configmap"]
    badges = json.loads(yq(".", configs[0]["data"]["config.yaml"])).get("badges") if configs else None
    errors = check(docs, badges)
    for error in errors:
        print(f"frostlink-metrics: {error}", file=sys.stderr)
    if errors:
        print("The keep list is in kube/clusters/frostlink/apps/observability/victoria/agent/kustomization.yaml", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
