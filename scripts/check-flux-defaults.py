#!/usr/bin/env python3
"""Check that the two copies of the Flux defaults stay equal (issue #4040).

The defaults live twice, because neither copy can reach the other's Kustomizations:
- kube/components/flux-defaults/kustomization.yaml patches the Kustomizations that `base`
  applies (the shared apps);
- the FluxInstance root patch in kube/apps/flux-system/flux-instance/base/helmrelease.yaml
  patches every Kustomization the root applies, except those labelled
  home-infra/flux-defaults: from-component.

This fails when the patch bodies or their targets differ (the root's labelSelector aside).

It also fails when the delete protection for the kube/ move is missing from the root, from
either copy, or from the `base` Kustomization of a cluster.
"""
import sys
from io import StringIO
from pathlib import Path

from ruamel.yaml import YAML  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parent.parent
COMPONENT = ROOT / "kube/components/flux-defaults/kustomization.yaml"
INSTANCE = ROOT / "kube/apps/flux-system/flux-instance/base/helmrelease.yaml"
BASES = [ROOT / f"kube/clusters/{c}/apps/flux-system/base/ks.yaml" for c in ("artemis", "frostlink")]
LABEL = "home-infra/flux-defaults!=from-component"
PRUNE = "kustomize.toolkit.fluxcd.io/prune"

yaml = YAML(typ="safe")


def load(text):
    return yaml.load(StringIO(text))


def component_patch():
    doc = load(COMPONENT.read_text())
    (entry,) = doc["patches"]
    return load(entry["patch"]), entry["target"]


def protected(spec):
    annotations = spec.get("commonMetadata", {}).get("annotations", {})
    return spec.get("deletionPolicy") == "Orphan" and annotations.get(PRUNE) == "disabled"


def instance_patch():
    doc = load(INSTANCE.read_text())
    for entry in doc["spec"]["values"]["instance"]["kustomize"]["patches"]:
        if entry.get("target", {}).get("name") != "flux-system":
            continue
        root = {op["path"].removeprefix("/spec/"): op["value"] for op in load(entry["patch"])}
        if "patches" in root:
            (inner,) = root["patches"]
            return load(inner["patch"]), inner["target"], root
    sys.exit(f"{INSTANCE.relative_to(ROOT)}: no /spec/patches op on the flux-system Kustomization")


def main():
    body_c, target_c = component_patch()
    body_i, target_i, root = instance_patch()
    errors = []
    if target_i.pop("labelSelector", None) != LABEL:
        errors.append(f"the root patch target must keep labelSelector: {LABEL}")
    if body_c != body_i:
        errors.append("the patch bodies differ")
    if target_c != target_i:
        errors.append(f"the targets differ: {target_c} != {target_i}")
    for error in errors:
        print(f"flux-defaults: {error}. Change both copies:", file=sys.stderr)
    if errors:
        print(f"  {COMPONENT.relative_to(ROOT)}\n  {INSTANCE.relative_to(ROOT)}", file=sys.stderr)
    specs = {"the root": root, COMPONENT.relative_to(ROOT): body_c["spec"], INSTANCE.relative_to(ROOT): body_i["spec"]}
    specs |= {p.relative_to(ROOT): load(p.read_text())["spec"] for p in BASES}
    bare = [name for name, spec in specs.items() if not protected(spec)]
    for name in bare:
        print(f"flux-defaults: {name} lost deletionPolicy Orphan or the {PRUNE}: disabled annotation", file=sys.stderr)
    return 1 if errors or bare else 0


if __name__ == "__main__":
    sys.exit(main())
