#!/usr/bin/env python3
"""Check the namespace menus and app folders under kube/ (issue #3333).

kube/clusters/<c>/apps/<ns>/<app>/ holds every app that a cluster runs with its own folder:
- a folder WITH a ks.yaml is an app that only this cluster runs, or a shared app with an extra part
  that only this cluster runs;
- a folder WITHOUT a ks.yaml holds this cluster's side of a shared app, whose ks.yaml lives in
  kube/base/<ns>/<app>/.
A shared app with no differences has no cluster folder: its ks.yaml points at ./kube/base/... and
reads the whole flux-system OCIRepository.

- Every kube/clusters/<c>/apps/<ns>/ has a kustomization.yaml, and it lists every <app>/ks.yaml in that
  folder. kube/clusters/<c>/apps/kustomization.yaml lists every <ns>/, because Flux skips one that is
  not listed (scripts/check-root-lists.sh checks that list).
- Every kube/base/<ns>/<app>/ has a ks.yaml, listed by kube/base/<ns>/kustomization.yaml.
- Every kube/base/<ns>/ menu is listed by kube/base/kustomization.yaml.
- Every menu entry points at a file or folder that exists.
- A cluster menu never lists kube/base. Only the Flux Kustomization `base` in
  kube/clusters/<c>/apps/flux-system/base/ks.yaml applies it, with path ./kube/base.
- Every shared ks.yaml path exists for every cluster, with ${CLUSTER} filled in.
- A cluster ks.yaml never repeats the name or the path of a shared Kustomization. Its path is a folder
  inside its own app folder, because the artifact of the app holds no other app. A cluster folder
  without a ks.yaml belongs to a shared app whose ks.yaml points into the cluster's apps/.
- No kube/clusters/<c>/overlays/ (merged into apps/ on 2026-11-23).
- Every namespace lives in kube/base/<ns>/namespace.yaml, listed by its base menu. No cluster
  folder holds a namespace.yaml, and every cluster namespace folder has a base namespace.
- kube/clusters/<c>/apps/flux-system/base/cluster-vars.yaml sets exactly the variables that the
  patch in kube/base/kustomization.yaml hands to the shared apps (Flux fills a missing one in as
  an empty value), with CLUSTER equal to the folder name. The flux-system menu lists it, `base`
  reads it, and no per-cluster patch replaces the whole postBuild of an app.
- No app reads the kube/base/ folder of another app, and no component reads kube/base/. `land` relies
  on this: a change to another shared app does not stop a landing. So a Flux patch adds only paths
  in kube/components/ or the cluster's components/, and every Kustomize file is named kustomization.yaml.
- No commented-out entries in a menu (delete the line instead).
"""
import re
import sys
from pathlib import Path

from ruamel.yaml import YAML  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parent.parent
KUBE = ROOT / "kube"
BASE = KUBE / "base"
PARENT_PATH = re.compile(r"[^\s\"',=\[\]{}]*\.\./[^\s\"',\[\]{}]*")
VARS_TARGET = {
    "group": "kustomize.toolkit.fluxcd.io",
    "kind": "Kustomization",
    "labelSelector": "home-infra/cluster-vars!=disabled",
}


def entries(menu: Path, errors: list) -> list:
    text = menu.read_text()
    rel = menu.relative_to(ROOT)
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(r"\s*#\s*-\s", line):
            errors.append(f"{rel}:{n}: commented-out entry, delete it instead: {line.strip()}")
    doc = YAML(typ="safe").load(text) or {}
    found = [str(e) for e in doc.get("resources", []) or []]
    for e in found:
        if not (menu.parent / e).resolve().exists():
            errors.append(f"{rel}: entry does not exist: {e}")
    return found


def require_listed(menu: Path, children, errors: list) -> None:
    listed = entries(menu, errors) if menu.exists() else []
    for child in children:
        entry = "./" + str(child.relative_to(menu.parent))
        if entry not in listed:
            errors.append(f"{menu.relative_to(ROOT)}: {entry} exists but is not listed")


def shared_paths() -> dict:
    """Map each shared app (ns/app) to the spec.path values of its ks.yaml."""
    out = {}
    for ks in sorted(BASE.glob("*/*/ks.yaml")):
        out[ks.parent.relative_to(BASE)] = [path for _, path in kustomizations(ks)]
    return out


def kustomizations(ks: Path) -> list:
    return [(doc["metadata"]["name"], doc["spec"].get("path", "")) for doc in YAML(typ="safe").load_all(ks.read_text()) if doc]


def main() -> int:
    errors: list = []
    yaml = YAML(typ="safe")
    handed_on: set = set()
    for patch in yaml.load((BASE / "kustomization.yaml").read_text()).get("patches", []):
        if patch.get("target") == VARS_TARGET:
            handed_on = {k for k, v in yaml.load(patch["patch"])["spec"]["postBuild"]["substitute"].items() if v == f"${{{k}}}"}
    if not handed_on:
        errors.append(f"kube/base/kustomization.yaml: no patch with the target {VARS_TARGET} hands on the cluster variables")
    shared = {p.relative_to(BASE) for p in BASE.glob("*/*") if p.is_dir()}
    paths = shared_paths()
    shared_names = {(ks.parts[-3], name) for ks in BASE.glob("*/*/ks.yaml") for name, _ in kustomizations(ks)}

    for app in sorted(shared):
        if not (BASE / app / "ks.yaml").is_file():
            errors.append(f"kube/base/{app}: a shared app needs its ks.yaml here")
    for ns in sorted({a.parts[0] for a in shared}):
        require_listed(BASE / ns / "kustomization.yaml", sorted((BASE / ns).glob("*/ks.yaml")), errors)
    require_listed(BASE / "kustomization.yaml", sorted(p.parent for p in BASE.glob("*/kustomization.yaml")), errors)
    for ns_file in sorted(BASE.glob("*/namespace.yaml")):
        require_listed(ns_file.parent / "kustomization.yaml", [ns_file], errors)
    for stray in sorted((KUBE / "clusters").glob("*/apps/**/namespace.yaml")):
        errors.append(f"{stray.relative_to(ROOT)}: namespaces live in kube/base/<ns>/namespace.yaml")

    for cluster in sorted(p for p in (KUBE / "clusters").iterdir() if (p / "apps").is_dir()):
        apps = cluster / "apps"
        if (cluster / "overlays").exists():
            errors.append(f"{(cluster / 'overlays').relative_to(ROOT)}: merged into apps/; move it there")
        link = apps / "flux-system" / "base" / "ks.yaml"
        if not link.is_file() or "  path: ./kube/base\n" not in link.read_text():
            errors.append(f"{link.relative_to(ROOT)}: the base Kustomization must exist with path ./kube/base")

        vars_file = link.parent / "cluster-vars.yaml"
        doc = yaml.load(vars_file.read_text()) if vars_file.is_file() else {}
        data = doc.get("data") or {}
        cluster_vars = {k for k, v in data.items() if v}
        if data.get("CLUSTER") != cluster.name or doc["metadata"]["name"] != "cluster-vars":
            errors.append(f"{vars_file.relative_to(ROOT)}: must be the ConfigMap cluster-vars with CLUSTER: {cluster.name}")
        if cluster_vars != handed_on:
            errors.append(f"{vars_file.relative_to(ROOT)}: sets {sorted(cluster_vars)}, but kube/base/kustomization.yaml hands on {sorted(handed_on)}")
        require_listed(apps / "flux-system" / "kustomization.yaml", [vars_file], errors)
        spec = yaml.load(link.read_text())["spec"] if link.is_file() else {}
        if spec.get("postBuild") != {"substituteFrom": [{"kind": "ConfigMap", "name": "cluster-vars"}]}:
            errors.append(f"{link.relative_to(ROOT)}: postBuild must be only substituteFrom the ConfigMap cluster-vars")
        if any(re.search(r"path: /spec/postBuild(/substitute)?$", p["patch"], re.M) for p in spec.get("patches", [])):
            errors.append(f"{link.relative_to(ROOT)}: a patch replaces a whole postBuild and drops the cluster variables; use a merge patch")

        for ns_dir in sorted(p for p in apps.iterdir() if p.is_dir()):
            menu = ns_dir / "kustomization.yaml"
            if not menu.is_file():
                errors.append(f"{ns_dir.relative_to(ROOT)}: no kustomization.yaml, so the cluster cannot build")
                continue
            if not (BASE / ns_dir.name / "namespace.yaml").is_file():
                errors.append(f"{ns_dir.relative_to(ROOT)}: no kube/base/{ns_dir.name}/namespace.yaml")
            for e in entries(menu, errors):
                if (menu.parent / e).resolve().is_relative_to(BASE):
                    errors.append(f"{menu.relative_to(ROOT)}: lists {e}; shared apps reach the cluster through the base Kustomization")
            require_listed(menu, sorted(ns_dir.glob("*/ks.yaml")), errors)

        for app_dir in sorted(p for p in apps.glob("*/*") if p.is_dir()):
            rel = app_dir.relative_to(apps)
            has_ks = (app_dir / "ks.yaml").is_file()
            for name, path in kustomizations(app_dir / "ks.yaml") if has_ks and rel != Path("flux-system/base") else []:
                where = f"{app_dir.relative_to(ROOT)}/ks.yaml: {name}"
                if (rel.parts[0], name) in shared_names:
                    errors.append(f"{where} is already a Kustomization in kube/base/{rel.parts[0]}")
                real = (ROOT / path).resolve()
                if real in {(ROOT / p.replace("${CLUSTER}", cluster.name)).resolve() for p in paths.get(rel, [])}:
                    errors.append(f"{where} applies {path}, which kube/base/{rel}/ks.yaml already applies")
                if not real.is_dir() or not real.is_relative_to(app_dir):
                    errors.append(f"{where}: path {path} is not a folder inside {app_dir.relative_to(ROOT)}")
            if not has_ks and rel != Path("flux-system/base"):
                if rel not in shared:
                    errors.append(f"{app_dir.relative_to(ROOT)}: no ks.yaml and no kube/base/{rel}")
                elif not any("/apps/" in p for p in paths.get(rel, [])):
                    errors.append(f"{app_dir.relative_to(ROOT)}: kube/base/{rel}/ks.yaml points at ./kube/base, so this folder is never read")

        for app, app_paths in paths.items():
            for path in app_paths:
                real = ROOT / path.replace("${CLUSTER}", cluster.name)
                if not real.is_dir():
                    errors.append(f"kube/base/{app}/ks.yaml: path {path} does not exist for {cluster.name}")

    for file in sorted([*KUBE.glob("**/kustomization.yml"), *KUBE.glob("**/Kustomization")]):
        errors.append(f"{file.relative_to(ROOT)}: name it kustomization.yaml, the only name the checks read")
    reads = {(file, file.parent, ref) for file in KUBE.glob("**/kustomization.yaml") for ref in PARENT_PATH.findall(file.read_text())}
    for file in sorted(KUBE.glob("**/ks.yaml")):
        for doc in yaml.load_all(file.read_text()):
            spec = (doc or {}).get("spec") or {}
            for cluster in (p.parent for p in (KUBE / "clusters").glob("*/apps")):
                path = ROOT / str(spec.get("path", ".")).replace("${CLUSTER}", cluster.name)
                reads |= {(file, path, ref) for ref in spec.get("components") or []}
                if path != BASE or not file.match("clusters/*/apps/flux-system/base/ks.yaml"):
                    reads.add((file, path, "."))
            for patch in spec.get("patches") or []:
                for ref in PARENT_PATH.findall(patch["patch"]) + re.findall(r"\S*kube/base\S*", patch["patch"]):
                    if not re.match(r"(\.\./)+components/", ref):
                        errors.append(f"{file.relative_to(ROOT)}: a patch adds the path {ref}; only a shared or cluster components/ folder is allowed there")
    for file, folder, ref in sorted(reads):
        parts = file.relative_to(KUBE).parts
        app = parts[1:3] if parts[0] == "base" else parts[3:5] if parts[2:3] == ("apps",) else ()
        real = (folder / ref).resolve()
        if real.is_relative_to(BASE) and real.relative_to(BASE).parts[:2] != app:
            errors.append(f"{file.relative_to(ROOT)}: reads {real.relative_to(ROOT)}, the base folder of another app")

    for e in errors:
        print(e)
    if errors:
        print(f"{len(errors)} menu problem(s)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
