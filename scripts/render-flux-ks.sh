#!/usr/bin/env bash
set -euo pipefail

repo="$1"
cluster="$2"
namespace="$3"
name="$4"
cluster_path="kube/clusters/$cluster"
other=artemis; [[ "$cluster" != artemis ]] || other=frostlink

# Stage only the cluster artifact inputs, including uncommitted changes but not ignored files.
work="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf -- "$work"' EXIT
git -C "$repo" ls-files --cached --others --exclude-standard -z -- \
    kube/apps kube/components "$cluster_path/apps" "$cluster_path/flux" ":(exclude,glob)kube/apps/*/*/$other/**" \
    | while IFS= read -r -d '' path; do
        [[ -f "$repo/$path" ]] || continue
        mkdir -p "$work/$(dirname "$path")"
        cp -P -- "$repo/$path" "$work/$path"
    done
# The commit hook exports Git paths for the original worktree.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
git -C "$work" init -q

# Give flate the operator-generated parent before it builds any of the children.
cat > "$work/$cluster_path/render-root.yaml" <<EOF
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: flux-system
  namespace: flux-system
spec:
  path: $cluster_path/flux
  prune: true
  sourceRef:
    kind: OCIRepository
    name: flux-system
  interval: 10m
EOF

FLATE_ALLOW_MISSING_KINDS=Secret flate build ks --no-progress --path "$work/$cluster_path" \
    --source-root "flux-system/flux-system=$work" --namespace "$namespace" --output yaml "$name"
