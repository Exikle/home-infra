import json
import subprocess
import sys


# kubectl get -f prints a List, including for a single input object.
LIVE = r"{range .items[*]}{.metadata.name}={.metadata.annotations.kustomize\.toolkit\.fluxcd\.io/ssa}{end}"
SSA = "kustomize.toolkit.fluxcd.io/ssa"


def objects(obj, path, version=None, kind=None):
    if obj.get("apiVersion") or obj.get("kind"):
        version, kind = obj["apiVersion"], obj["kind"]
    if isinstance(obj.get("items"), list):
        for index, item in enumerate(obj["items"]):
            # kubectl infers the type of items in typed lists such as PodList.
            yield from objects(item, (*path, index), version, kind.removesuffix("List"))
    else:
        yield obj["metadata"], path, version, kind


def kind_is_absent(kubectl, version, kind):
    # A REST mapper miss alone can also mean discovery failed. Check the live API.
    path = f"/apis/{version}" if "/" in version else f"/api/{version}"
    result = subprocess.run([*kubectl, "get", "--raw", path], capture_output=True)
    if result.returncode:
        return result.stderr.startswith(b"Error from server (NotFound): ")
    discovery = json.loads(result.stdout)
    return discovery["groupVersion"] == version and not any(
        resource["kind"] == kind for resource in discovery["resources"]
    )


def main(context, kubeconfig):
    rendered = sys.stdin.buffer.read()
    parsed = subprocess.check_output(
        ["yq", "-o=json", "-I=0", "[documentIndex, .] | select(.[1] != null)", "-"],
        input=rendered,
        stderr=subprocess.DEVNULL,
    )
    kubectl = [
        "kubectl", "--context", context, "--kubeconfig", kubeconfig, "--request-timeout=15s",
    ]
    documents = map(json.loads, parsed.splitlines())
    entries = (entry for index, obj in documents for entry in objects(obj, (index,)))
    kept = 0
    skipped = []
    for metadata, path, version, kind in entries:
        name = metadata["name"]
        namespace = metadata.get("namespace")
        identity = {"apiVersion": version, "kind": kind, "metadata": {"name": name}}
        if namespace:
            identity["metadata"]["namespace"] = namespace
        result = subprocess.run(
            [*kubectl, "get", "--ignore-not-found", "-o", f"jsonpath={LIVE}", "-f", "-"],
            input=json.dumps(identity).encode(),
            capture_output=True,
        )
        resource = f"{kind}/{namespace + '/' if namespace else ''}{name}"
        if result.returncode:
            # Leave unregistered kinds to kubectl apply. It can still apply the CRD
            # in the same input and report the unresolved kind as it did before.
            if not (
                result.stderr.startswith(b"error: resource mapping not found")
                and kind_is_absent(kubectl, version, kind)
            ):
                sys.exit(f"Could not read live {resource!r} ({version!r})")
        exists, _, live = result.stdout.decode().partition("=")
        wanted = (metadata.get("annotations") or {}).get(SSA)
        if live == "Ignore":
            print(f"Skipping {resource!r} (live SSA annotation is Ignore)", file=sys.stderr)
            skipped.append(path)
        elif exists and wanted == "IfNotPresent":
            print(f"Skipping {resource!r} (SSA annotation is IfNotPresent and it exists)", file=sys.stderr)
            skipped.append(path)
        else:
            kept += 1

    if not kept and not skipped:
        sys.exit("No objects passed to apply")
    if not kept:
        return
    if skipped:
        # Delete later list items first so the earlier indices still refer to the same items.
        edits = []
        for index, *items in reversed(skipped):
            if items:
                path = "".join(f".items[{item}]" for item in items)
                edits.append(f"del(select(documentIndex == {index}){path})")
            else:
                edits.append(f"select(documentIndex != {index})")
        # Keep YAML scalar spelling, including values such as octal file modes.
        rendered = subprocess.check_output(
            ["yq", " | ".join(edits), "-"], input=rendered, stderr=subprocess.DEVNULL
        )
    sys.stdout.buffer.write(rendered)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (AttributeError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
        # Parser and kubectl errors can contain values from manifests or live objects.
        sys.exit("Could not filter the apply input. Check the render and cluster API access.")
