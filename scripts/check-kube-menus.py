#!/usr/bin/env python3
"""Check the lists and app folders under kube/ (issue #3333).

An app is one folder, kube/apps/<ns>/<app>/:
- ks.yaml holds its Flux Kustomizations. An extra part that only one cluster runs has its ks.yaml in
  <cluster>/ instead.
- base/ holds what the clusters share. <cluster>/ exists for each cluster that runs the app.

What a cluster runs is what Flux reaches from kube/clusters/<c>/flux/kustomization.yaml and from the
path of the Flux Kustomization `base`, kube/clusters/<c>/apps. This script follows the same lists:

- Every entry exists, is listed once, and is not commented out.
- Every ks.yaml and every loose file in kube/apps/<ns>/ is listed by a list of its own namespace.
  Every namespace.yaml is listed on every cluster.
- A component of a list is a folder in kube/components/.
- A cluster folder exists exactly when that cluster lists the app. It reads base/ if the app has one,
  and a cluster reads every folder and file of an app that is not a component.
- A Kustomization name is used once per namespace and cluster. Its path is a folder inside
  <app>/<cluster>/ and its source is the artifact of the app, because that holds no other app.
- cluster-vars.yaml sets exactly the variables that kube/components/cluster-vars hands to the
  apps (Flux fills a missing one in as an empty value), with CLUSTER equal to the folder name. No
  per-cluster patch replaces the whole postBuild of an app.
- No app reads another app or the folder of another cluster, base/ reads no cluster folder, and no
  component reads an app. `land` relies on this: a change to another app does not stop a landing.
  A Flux patch adds only paths in kube/components/.
- Everything in the dependsOn of a Kustomization, or of a patch on one, runs on the same cluster.
- Every namespace, volume claim, database cluster, certificate and CRD keeps its prune: disabled.
- A Kustomization and its components use only ${NAME}s that it or the cluster sets, because Flux fills
  in any other as empty. It sets none that nothing uses, because that is a typing mistake.
- kube/clusters/<c>/apps/ holds lists only, and every Kustomize file is named kustomization.yaml.
"""
import collections
import os
import re
import sys
from pathlib import Path

from ruamel.yaml import YAML  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parent.parent
KUBE = ROOT / "kube"
APPS = KUBE / "apps"
COMPONENTS = KUBE / "components"
LINK = "flux/ks.yaml"
LINK_PATH = "./kube/clusters/{cluster}/apps"
VARS = COMPONENTS / "cluster-vars/kustomization.yaml"
PARENT_PATH = re.compile(r"(?<![^\s\"',=\[{])(?:[^\s\"',=\[\]{}]*/)?\.\.(?:/[^\s\"',\[\]{}]*)?(?![^\s\"',\]}])")
VARS_TARGET = {
    "group": "kustomize.toolkit.fluxcd.io",
    "kind": "Kustomization",
    "labelSelector": "home-infra/cluster-vars!=disabled",
}
KEEP = re.compile(r"^kind: *[\"']?(Namespace|PersistentVolumeClaim|Cluster|Certificate|CustomResourceDefinition)\b", re.M)
LIST_KEYS = {"apiVersion", "kind", "namespace", "components", "patches", "resources"}
CLUSTERS = sorted(p.parent.name for p in KUBE.glob("clusters/*/flux"))

errors: list = []
literal: set = set()


def name(path: Path) -> str:
    return str(path.relative_to(ROOT))


def load(path: Path) -> list:
    return [doc for doc in YAML(typ="safe").load_all(path.read_text()) if doc]


def join(folder: Path, ref: str) -> Path:
    return Path(os.path.normpath(folder / ref))


def walk(menu: Path, found: list) -> None:
    """Add every (list, file) that Flux reads from this list."""
    if not menu.is_file():
        errors.append(f"{name(menu)}: does not exist, so the cluster cannot build")
        return
    doc = (load(menu) or [{}])[0]
    for key in sorted(set(doc) - LIST_KEYS):
        errors.append(f"{name(menu)}: a list holds no {key}")
    for entry in doc.get("components") or []:
        target = join(menu.parent, str(entry))
        if not target.is_relative_to(COMPONENTS) or not (target / "kustomization.yaml").is_file():
            errors.append(f"{name(menu)}: component {entry} is not a folder in kube/components/")
    for entry in doc.get("resources") or []:
        target = join(menu.parent, str(entry))
        if target.is_dir() and not (menu.parent in KUBE.glob("clusters/*/apps") and target.parent == menu.parent):
            errors.append(f"{name(menu)}: lists the folder {entry}; list the ks.yaml of an app instead")
        elif target.is_dir():
            walk(target / "kustomization.yaml", found)
        elif not target.is_file():
            errors.append(f"{name(menu)}: entry does not exist: {entry}")
        else:
            found.append((menu, target))
            loose = target.parent.parent == APPS or target.parent == menu.parent and menu.parent.name == "flux"
            if not loose and not (target.is_relative_to(APPS) and target.name == "ks.yaml"):
                errors.append(f"{name(menu)}: lists {entry}; list the ks.yaml of an app, or a file in kube/apps/<ns>/, instead")
            if target.is_relative_to(APPS) and not menu.parent.name == doc.get("namespace") == target.relative_to(APPS).parts[0]:
                errors.append(f"{name(menu)}: lists {entry}, which belongs to the list of another namespace")


def follow(folder: Path, seen: set) -> None:
    """Add every folder and file that the kustomization.yaml in this folder reads."""
    menu = folder / "kustomization.yaml"
    if folder in seen or not menu.is_file():
        return
    seen.add(folder)
    doc = (load(menu) or [{}])[0]
    for entry in [*(doc.get("resources") or []), *(doc.get("components") or [])]:
        target = join(folder, str(entry))
        if "://" in str(entry):
            continue
        if not target.is_file() and not (target / "kustomization.yaml").is_file():
            errors.append(f"{name(menu)}: entry does not exist: {entry}")
        elif target.is_file():
            seen.add(target)
        else:
            follow(target, seen)
    files = [p["path"] for p in doc.get("patches") or [] if "path" in p]
    for made in [*(doc.get("configMapGenerator") or []), *(doc.get("secretGenerator") or [])]:
        inputs = [str(f).split("=", 1)[-1] for f in [*(made.get("files") or []), *(made.get("envs") or [])]]
        files += inputs
        # Flux fills in nothing in a Secret, because its data is encoded, or in an object that opts out.
        notes = {k: v for o in (doc.get("generatorOptions"), made.get("options")) for k, v in ((o or {}).get("annotations") or {}).items()}
        if made in (doc.get("secretGenerator") or []) or notes.get("kustomize.toolkit.fluxcd.io/substitute") == "disabled":
            literal.update(join(folder, f) for f in inputs)
    for entry in files:
        seen.add(join(folder, entry))
        if not join(folder, entry).is_file():
            errors.append(f"{name(menu)}: file does not exist: {entry}")


def patches(menu: Path) -> list:
    """Return (file, target, text) for each patch of a list or of the link."""
    doc = (load(menu) or [{}])[0]
    out = []
    for patch in (doc.get("spec") or doc).get("patches") or []:
        file = join(menu.parent, patch["path"]) if "path" in patch else menu
        if not file.is_file():
            errors.append(f"{name(menu)}: patch does not exist: {patch['path']}")
            continue
        if file != menu and menu == VARS:
            errors.append(f"{name(menu)}: write the patch {patch['path']} inline")
        elif file != menu and not re.fullmatch(rf"kube/apps/[^/]+/[^/]+/{menu.relative_to(KUBE / 'clusters').parts[0]}/ks-patch[^/]*\.yaml", name(file)):
            errors.append(f"{name(menu)}: patch {patch['path']} must be kube/apps/<ns>/<app>/<cluster>/ks-patch*.yaml, because land finds it there")
        out.append((file, patch.get("target") or {}, file.read_text() if "path" in patch else str(patch["patch"])))
    return out


def check_cluster(cluster: str, read: set) -> set:
    home = KUBE / "clusters" / cluster
    link = home / LINK
    wanted = LINK_PATH.format(cluster=cluster)
    doc = load(link)[0] if link.is_file() else {}
    spec = doc.get("spec") or {}
    if doc.get("metadata", {}).get("name") != "base" or spec.get("prune") is not True or spec.get("suspend"):
        errors.append(f"{name(link)}: must be the Kustomization base, with prune: true and not suspended")
    if spec.get("sourceRef") != {"kind": "OCIRepository", "name": "flux-system", "namespace": "flux-system"}:
        errors.append(f"{name(link)}: sourceRef must be the OCIRepository flux-system in flux-system")
    if spec.get("path") != wanted:
        errors.append(f"{name(link)}: the base Kustomization must exist with path {wanted}")
        return set()
    by_root: list = []
    by_base: list = []
    walk(home / "flux/kustomization.yaml", by_root)
    menu = ROOT / wanted / "kustomization.yaml"
    walk(menu, by_base)
    vars_file = link.parent / "cluster-vars.yaml"
    for file in (link, vars_file):
        if file not in [target for _, target in by_root]:
            errors.append(f"{name(file)}: the root of {cluster} does not list it")
    for target, count in collections.Counter(target for _, target in by_root + by_base).items():
        if count > 1:
            errors.append(f"{name(target)}: {cluster} lists it {count} times")

    handed_on: set = set()
    for _, target, text in patches(VARS):
        if target == VARS_TARGET:
            handed_on = {k for k, v in YAML(typ="safe").load(text)["spec"]["postBuild"]["substitute"].items() if v == f"${{{k}}}"}
    if not handed_on:
        errors.append(f"{name(VARS)}: no patch with the target {VARS_TARGET} hands on the cluster variables")
    config = load(vars_file)[0] if vars_file.is_file() else {"metadata": {}}
    data = config.get("data") or {}
    if data.get("CLUSTER") != cluster or config["metadata"].get("name") != "cluster-vars":
        errors.append(f"{name(vars_file)}: must be the ConfigMap cluster-vars with CLUSTER: {cluster}")
    if {k for k, v in data.items() if v} != handed_on:
        errors.append(f"{name(vars_file)}: sets {sorted(data)}, but {name(VARS)} hands on {sorted(handed_on)}")
    if spec.get("postBuild") != {"substituteFrom": [{"kind": "ConfigMap", "name": "cluster-vars"}]}:
        errors.append(f"{name(link)}: postBuild must be only substituteFrom the ConfigMap cluster-vars")

    names: dict = {("flux-system", "base"): (link, None)}
    runs = set()
    needs: list = []
    fills: dict = {}
    filled = {target for _, target in by_base}
    for _, file in by_root + by_base:
        if file.name == "ks.yaml" and file.is_relative_to(APPS):
            ns, app, *side = file.relative_to(APPS).parts[:-1]
            if side and side != [cluster]:
                errors.append(f"{name(file)}: {cluster} lists the ks.yaml of another cluster")
            runs.add((ns, app))
            for doc in load(file):
                ks = doc["metadata"]["name"]
                where = f"{name(file)}: {ks}"
                if (ns, ks) in names:
                    errors.append(f"{where} is already a Kustomization in {name(names[ns, ks][0])}")
                path = check_source(where, doc["spec"], APPS / ns / app, cluster)
                names[ns, ks] = (file, path)
                needs += [(where, ns, d) for d in doc["spec"].get("dependsOn") or []]
                if path:
                    fills[ks, path] = (where, [join(path, c) for c in doc["spec"].get("components") or []],
                                       {k: v or "" for k, v in ((doc["spec"].get("postBuild") or {}).get("substitute") or {}).items()},
                                       (doc["metadata"].get("labels") or {}).get("home-infra/cluster-vars") == "disabled")

    for source, file, target, text in [(m, *p) for m in {menu, link, *(m for m, _ in by_root + by_base)} for p in patches(m)]:
        read.add(file)
        filled.add(file)
        if re.search(r"path: /spec/postBuild(/substitute)?$", text, re.M):
            errors.append(f"{name(file)}: a patch replaces a whole postBuild and drops the cluster variables; use a merge patch")
        body = YAML(typ="safe").load(text)
        if isinstance(body, list):
            added = []
            for op in body:
                if re.fullmatch(r"/spec/dependsOn(/[^/]+)?", op["path"]):
                    added.append(op.get("value"))
                elif op["path"].startswith("/spec/dependsOn/"):
                    errors.append(f"{name(file)}: patch a whole dependsOn entry, not {op['path']}")
        else:
            added = [(body.get("spec") or {}).get("dependsOn")]
        for value in added:
            needs += [(name(file), source.parent.name, d) for d in (value if isinstance(value, list) else [value]) if d]
        if isinstance(body, list):
            sets = {op["path"].rpartition("/")[2]: None if op["op"] == "remove" else op.get("value", "")
                    for op in body if op["path"].startswith("/spec/postBuild/substitute/")}
        else:
            sets = ((body.get("spec") or {}).get("postBuild") or {}).get("substitute") or {}
        for (ks, path), (_, parts, own, _) in fills.items():
            if ks == target.get("name"):
                own.update(sets)
                parts += [join(path, ref) for ref in PARENT_PATH.findall(text)]
        refs = PARENT_PATH.findall(text) + re.findall(r"\S*kube/apps\S*", text)
        hits = [path for (_, ks), (_, path) in names.items() if ks == target.get("name")]
        if target.get("name") and len(hits) != 1:
            errors.append(f"{name(file)}: a patch targets {target['name']}, which {cluster} lists {len(hits)} times")
        if file != source and not target.get("name"):
            errors.append(f"{name(source)}: patch {name(file)} needs target.name, because land finds it by the app that it changes")
        owners = {APPS.joinpath(*owner.relative_to(APPS).parts[:2]) / cluster for (_, ks), (owner, _) in names.items() if ks == target.get("name") and owner.is_relative_to(APPS)}
        if file != source and owners and file.parent not in owners:
            errors.append(f"{name(file)}: a patch targets {target['name']}, so it belongs in the {cluster}/ folder of that app, where land finds it")
        for ref in refs:
            real = [join(path, ref) for path in hits if path]
            if not real or not all(p.is_relative_to(COMPONENTS) and (p / "kustomization.yaml").is_file() for p in real):
                errors.append(f"{name(file)}: a patch adds the path {ref}; only a folder in kube/components/ is allowed there")
    for where, ns, need in needs:
        if (need.get("namespace", ns), need["name"]) not in names:
            errors.append(f"{where}: dependsOn {need.get('namespace', ns)}/{need['name']}, which {cluster} does not run")
    for (_, path), (where, parts, own, plain) in fills.items():
        for key in sorted(key for key, value in own.items() if value is not None and not str(value).strip()):
            errors.append(f"{where}: sets {key} to nothing")
        own = {key for key, value in own.items() if value is not None}
        if not plain or own:
            check_variables(where, [path, *parts], own, set() if plain else handed_on)
    for file in sorted(filled):
        for key in sorted({key for key, default in variables(file) if not default} - set(data)) if file.suffix == ".yaml" else []:
            errors.append(f"{name(file)}: base fills in ${{{key}}}, but {name(vars_file)} does not set it")
    for stray in sorted(home.glob("apps/**/*")):
        if stray.is_file() and stray.name not in ("kustomization.yaml", ".DS_Store"):
            errors.append(f"{name(stray)}: kube/clusters/{cluster}/apps/ holds lists only; apps live in kube/apps/")
    for old in ("components", "overlays"):
        if (home / old).exists():
            errors.append(f"{name(home / old)}: must not exist; use kube/components/ and kube/apps/")

    for folder in sorted(APPS.glob(f"*/*/{cluster}")):
        if folder.relative_to(APPS).parts[:2] not in runs:
            errors.append(f"{name(folder)}: {cluster} does not list this app")
    seen: set = set()
    for _, path in names.values():
        if path:
            follow(path, seen)
    read |= seen
    for ns, app in sorted(runs):
        base = APPS / ns / app / "base"
        if base.is_dir() and not any(p.is_relative_to(base) for p in seen):
            errors.append(f"{name(APPS / ns / app / cluster)}: reads nothing from base/")
        if not (APPS / ns / app / cluster).is_dir():
            errors.append(f"{name(APPS / ns / app)}: {cluster} lists this app, but it has no {cluster}/ folder")
    files = {target for _, target in by_root + by_base}
    for file in sorted(APPS.glob("*/namespace.yaml")):
        if file not in files:
            errors.append(f"{name(file)}: exists but {cluster} does not list it")
    return files


def check_source(where: str, spec: dict, home: Path, cluster: str) -> "Path | None":
    source = spec.get("sourceRef") or {}
    if (source.get("kind"), source.get("name")) != ("ExternalArtifact", home.name) or source.get("namespace", home.parent.name) != home.parent.name:
        # An artifact that the app itself makes from an outside source, such as the CNPG catalogue, has its own folders.
        made = [a["name"] for f in home.glob("**/artifactgenerator.yaml") for d in load(f) for a in d["spec"]["artifacts"]]
        if source.get("kind") == "ExternalArtifact" and source.get("name") in made:
            return None
        errors.append(f"{where}: sourceRef must be the ExternalArtifact {home.name}")
    path = str(spec.get("path") or ".")
    real = join(ROOT, path.replace("${CLUSTER}", cluster))
    if not real.is_dir() or not real.is_relative_to(home / cluster):
        errors.append(f"{where}: path {path} is not a folder inside {name(home / cluster)}")
    elif not (real / "kustomization.yaml").is_file():
        errors.append(f"{where}: {name(real)} has no kustomization.yaml")
    for ref in spec.get("components") or []:
        part = join(real, ref)
        if not part.is_relative_to(COMPONENTS) or not (part / "kustomization.yaml").is_file():
            errors.append(f"{where}: component {ref} is not a folder in kube/components/")
    for patch in spec.get("patches") or []:
        for ref in PARENT_PATH.findall(patch["patch"]):
            errors.append(f"{where}: a patch adds the path {ref}; only a folder in kube/components/ is allowed there")
    return real


def check_reads() -> None:
    for file in sorted([*KUBE.glob("**/kustomization.yml"), *KUBE.glob("**/Kustomization")]):
        errors.append(f"{name(file)}: name it kustomization.yaml, the only name the checks read")
    for file in sorted(KUBE.glob("**/kustomization.yaml")):
        for n, line in enumerate(file.read_text().splitlines(), 1):
            if re.match(r"\s*#\s*-\s", line):
                errors.append(f"{name(file)}:{n}: commented-out entry, delete it instead: {line.strip()}")
        in_app = file.is_relative_to(APPS)
        if not in_app and not file.is_relative_to(COMPONENTS):
            continue
        home = APPS.joinpath(*file.relative_to(APPS).parts[:2]) if in_app else COMPONENTS
        side = file.relative_to(home).parts[0]
        for ref in PARENT_PATH.findall(file.read_text()):
            real = join(file.parent, ref)
            shared = real.is_relative_to(COMPONENTS)
            own = real.is_relative_to(home) and real != home and real.relative_to(home).parts[0] in ("base", side)
            if not shared and not (in_app and own):
                errors.append(f"{name(file)}: reads {ref}; only its own folder, its base/ and kube/components/ are allowed")


def variables(file: Path) -> list:
    """Return (name, has a default) for each ${NAME} that Flux fills in."""
    docs = [d for d in re.split(r"^---", file.read_text(errors="replace"), flags=re.M) if "kustomize.toolkit.fluxcd.io/substitute: disabled" not in d]
    return [(key, bool(default)) for d in docs for key, default in re.findall(r"(?<!\$)\$\{(\w+)\b(:?[-=])?", d)]


def check_variables(where: str, folders: list, own: set, given: set) -> None:
    """Every variable that the files of a Kustomization use is set, and every one that it sets is used."""
    seen: set = set()
    for folder in folders:
        follow(folder, seen)
    files = sorted(p / "kustomization.yaml" if p.is_dir() else p for p in seen)
    used = {file: variables(file) for file in files if file.is_file() and file not in literal}
    for file, found in used.items():
        for key in sorted({key for key, default in found if not default} - own - given):
            errors.append(f"{where}: nothing sets ${{{key}}}, which {name(file)} uses, so Flux fills in an empty value; write $${{{key}}} to keep the text")
    for key in sorted(own - {key for found in used.values() for key, _ in found}):
        errors.append(f"{where}: sets {key}, but no file of it or its components uses that; is it misspelled?")


def check_manifests() -> None:
    for file in sorted([*APPS.glob("**/*.yaml"), *COMPONENTS.glob("**/*.yaml")]):
        text = file.read_text()
        for doc in load(file) if KEEP.search(text) and file.name != "kustomization.yaml" else []:
            meta = doc.get("metadata") or {}
            kept = (meta.get("annotations") or {}).get("kustomize.toolkit.fluxcd.io/prune") == "disabled"
            if KEEP.fullmatch(f"kind: {doc['kind']}") and not kept:
                errors.append(f"{name(file)}: {doc['kind']} {meta.get('name')} needs the annotation kustomize.toolkit.fluxcd.io/prune: disabled")
    given = {key for file in KUBE.glob("clusters/*/flux/cluster-vars.yaml") for key in load(file)[0].get("data") or {}}
    for file in sorted(p for p in COMPONENTS.glob("**/*.yaml") if "resources" not in p.parts):
        for key in sorted({key for key, default in variables(file) if not default} - given - {"APP"}):
            errors.append(f"{name(file)}: ${{{key}}} has no default; a component may leave only APP and the cluster variables without one")
    for app in sorted(p for p in APPS.glob("*/*") if p.is_dir()):
        flux = "".join(p.read_text() for p in sorted(app.glob("**/ks*.yaml")))
        made = {join(menu.parent, str(entry)) for menu in app.glob("**/kustomization.yaml") for entry in (load(menu) or [{}])[0].get("resources") or []}
        for file in sorted(p for p in made if p.is_file()) if re.search(r"^  prune: false$", flux, re.M) else []:
            for doc in load(file):
                if isinstance(doc, dict) and doc.get("kind") == "HelmRelease" and (doc["metadata"].get("annotations") or {}).get("kustomize.toolkit.fluxcd.io/prune") != "disabled":
                    errors.append(f"{name(file)}: HelmRelease {doc['metadata']['name']}: the app has prune: false, so this needs the annotation kustomize.toolkit.fluxcd.io/prune: disabled")


def main() -> int:
    listed: set = set()
    read: set = set()
    for cluster in CLUSTERS:
        listed |= check_cluster(cluster, read)
    waiting = set()
    for folder in sorted({p.parent for p in APPS.glob("*/*/**/kustomization.yaml")} - read):
        # A component can wait for a rebuild, such as the initdb one of postgres.
        if (load(folder / "kustomization.yaml") or [{}])[0].get("kind") == "Component":
            waiting.add(folder)
        else:
            errors.append(f"{name(folder)}: no cluster reads this folder")
    for file in sorted(p for p in APPS.glob("*/*/*/**/*") if p.is_file() and p not in read):
        if file.name not in ("kustomization.yaml", "ks.yaml", ".DS_Store") and not waiting & set(file.parents):
            errors.append(f"{name(file)}: no kustomization.yaml reads this file")
    if (KUBE / "base").exists():
        errors.append("kube/base: must not exist; apps live in kube/apps/")
    for app in sorted(p for p in APPS.glob("*/*") if p.is_dir()):
        sides = {p.name for p in app.iterdir()}
        if sides - {"ks.yaml", "base", *CLUSTERS}:
            errors.append(f"{name(app)}: holds {sorted(sides - {'ks.yaml', 'base', *CLUSTERS})}; only ks.yaml, base/ and cluster folders are allowed")
        if not sides & set(CLUSTERS):
            errors.append(f"{name(app)}: no cluster folder, so no cluster runs it")
    loose = [p for p in APPS.glob("*/*") if p.is_file() and p.name != ".DS_Store"]
    for file in sorted({*APPS.glob("*/*/ks.yaml"), *APPS.glob("*/*/*/ks.yaml"), *loose} - listed):
        errors.append(f"{name(file)}: exists but no cluster lists it")
    for folder in sorted(p for p in APPS.iterdir() if p.is_dir()):
        if not (folder / "namespace.yaml").is_file():
            errors.append(f"{name(folder)}: no namespace.yaml")
    check_reads()
    check_manifests()

    for e in dict.fromkeys(errors):
        print(e)
    if errors:
        print(f"{len(dict.fromkeys(errors))} menu problem(s)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
