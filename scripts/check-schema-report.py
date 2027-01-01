#!/usr/bin/env python3
"""Turn `flux-schema validate -o json` reports into CI errors and warnings (ci.md § render)."""

import collections
import json
import sys


def always_published(api_version):
    """Kubernetes and Flux APIs. If one has no schema, the catalogue moved or the API is gone."""
    group = api_version.rpartition("/")[0]
    return "." not in group or group.endswith((".k8s.io", ".fluxcd.io", "fluxcd.controlplane.io"))


def real_violations(violations):
    """Drop "validation failed" lines that only wrap other lines."""
    paths = [v.get("path", "") for v in violations]
    kept = []
    for v in violations:
        path, message = v.get("path", ""), v["message"]
        if message == "validation failed" and any(p.startswith(path + "/") for p in paths):
            continue
        kept.append(f"{path}: {message}" if path else message)
    return kept


def broken_schema(result):
    """True if the schema arrived but cannot be read. Any other load error is an outage."""
    return any(": parse schema: " in v["message"] or ": compile schema: " in v["message"] for v in result.get("violations") or [])


def check(report):
    """Return (errors, warnings, summary) for one report."""
    errors, unloaded, missing = [], [], collections.Counter()
    results = report["report"]["results"]
    for r in results:
        res = r.get("resource") or {}
        name = f"{res.get('kind')} {res.get('namespace', '')}/{res.get('name')}" if res else f"document {r['idx']}"
        reason = r.get("reason")
        if reason == "schema-not-found":
            missing[f"{res.get('apiVersion')} {res.get('kind')}"] += 1
        elif reason == "schema-load-error" and not broken_schema(r):
            unloaded.append(name)
        elif r["status"] not in ("valid", "skipped"):
            violations = r.get("violations") or [{"message": reason or r["status"]}]
            errors += [f"{name} {v}" for v in real_violations(violations)]
    errors += [f"no schema for {kind}: the schema catalogue is broken or moved" for kind in sorted(missing) if always_published(kind.split()[0])]
    if not results:
        errors.append("the report holds no objects")
    warnings = []
    if unloaded:
        warnings.append(f"{len(unloaded)} objects not checked, because their schema did not download. First: {unloaded[0]}")
    summary = [f"{len(results)} objects, {sum(missing.values())} without a schema"]
    summary += [f"no schema: {kind} ({n})" for kind, n in sorted(missing.items())]
    return errors, warnings, summary


def main(paths):
    failed = False
    for path in paths:
        with open(path) as f:
            errors, warnings, summary = check(json.load(f))
        print(path, *summary, sep="\n  ")
        for w in warnings:
            print(f"::warning::{w}")
        for e in errors:
            print(f"::error::{e}")
        failed |= bool(errors)
    return failed


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
