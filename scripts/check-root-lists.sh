#!/usr/bin/env bash
# Check that Flux reaches every namespace folder. It skips a folder that these lists do not name, with no error.
# usage: check-root-lists.sh [<commit or tree>]. Without one, it reads the staged files.
set -euo pipefail
tree=${1:-$(git write-tree)}
fail=0

error() {
    echo "::error::$1"
    fail=1
}

# The list must hold exactly these entries and nothing else. Everything in the folder must be one of them.
check() {
    local dir=$1 want got names name
    shift
    want=$(printf '%s\n' "apiVersion: kustomize.config.k8s.io/v1beta1" "kind: Kustomization" "resources:" "${@/#/  - }")
    got=$(git show "$tree:$dir/kustomization.yaml" | sed -e '1{/^---$/d}' -e '/^#/d') || got=
    if [[ "$got" != "$want" ]]; then
        diff <(echo "$got") <(echo "$want") || true
        error "$dir/kustomization.yaml must hold exactly its list, in order (see the diff above)"
    fi
    names=$(git ls-tree --name-only "$tree:$dir")
    while read -r name; do
        [[ "$name" == kustomization.yaml || " $* " == *" ./$name "* ]] || error "$dir/$name: nothing lists this, so Flux never reads it"
    done <<< "$names"
}

for c in artemis frostlink; do
    folders=$(git ls-tree -d --name-only "$tree:kube/clusters/$c/apps" | LC_ALL=C sort)
    mapfile -t folders <<< "$folders"
    check "kube/clusters/$c/apps" "${folders[@]/#/./}"
    check "kube/clusters/$c/flux" ../apps
    file=kube/clusters/$c/apps/flux-system/flux-instance/app/values.yaml
    start=$(git show "$tree:$file" | yq .instance.sync.path) || start=
    [[ "$start" == "kube/clusters/$c/flux" ]] || error "$file: sync.path must be kube/clusters/$c/flux"
done
exit "$fail"
