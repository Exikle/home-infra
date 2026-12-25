#!/usr/bin/env bash
#MISE description="Land a tested branch: rebase if needed, ff-merge and push, wait for the Flux artifact, resume, remove the worktree"
#MISE confirm={ message = "Land {{ usage.branch }} on main and push it? Run this only after the live deployment was confirmed.", default = "no" }
#USAGE arg "<branch>" help="Branch name, <type>/<slug>"
#USAGE arg "<target>" var=#true help="Tested Kustomization, <cluster>:<ns>/<ks>"
#USAGE flag "--force" help="Land even if main moved under the tested Kustomizations"
set -euo pipefail
: "${usage_branch:?}" "${usage_target:?}"

main="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
dir="$(mise run -q //:wt:dir "$usage_branch")"
targets=()
eval "targets=(${usage_target})"
git_main() { git -C "$main" "$@"; }
kc() { local c="$1"; shift; KUBECONFIG="$main/kube/clusters/$c/kubeconfig" kubectl --context "$c" "$@"; }
clusters="$(printf '%s\n' "${targets[@]}" | cut -d: -f1 | sort -u)"

for t in "${targets[@]}"; do
    [[ "$t" =~ ^[a-z0-9-]+:[^/:]+/[^/:]+$ && -d "$main/kube/clusters/${t%%:*}" ]] \
        || mise run //:log fatal "Target must be <cluster>:<ns>/<ks>" target "$t"
done

# Checks before anything moves
git_main rev-parse --verify -q "refs/heads/$usage_branch" >/dev/null || mise run //:log fatal "No such branch" branch "$usage_branch"
[[ -d "$dir" ]] || mise run //:log fatal "No worktree for the branch" dir "$dir"
[[ -n "$(git_main log --oneline "main..$usage_branch")" ]] || mise run //:log fatal "Branch has no commits ahead of main" branch "$usage_branch"
[[ -z "$(git -C "$dir" status --porcelain)" ]] || mise run //:log fatal "Worktree is not clean" dir "$dir"
[[ "$(git_main branch --show-current)" == "main" ]] || mise run //:log fatal "Main checkout is not on main" dir "$main"
[[ -z "$(git_main status --porcelain)" ]] || mise run //:log fatal "Main checkout is not clean" dir "$main"

git_main fetch origin
base="$(git_main merge-base "$usage_branch" origin/main)"
if [[ "$base" != "$(git_main rev-parse origin/main)" ]]; then
    changed="$(git_main diff --name-only "$base" origin/main)"
    patterns=(kube/base/ kube/components/)
    for t in "${targets[@]}"; do
        c="${t%%:*}"; nsks="${t#*:}"
        kpath="$(find "$dir/kube/clusters/$c/apps/${nsks%/*}" "$dir/kube/base/${nsks%/*}" -name ks.yaml -print0 2>/dev/null \
            | xargs -0 -r yq -r "select(.kind == \"Kustomization\" and .metadata.name == \"${nsks#*/}\") | .spec.path" \
            | grep -v -e '^$' -e '^null$' | head -1 || true)"
        [[ -n "$kpath" ]] || mise run //:log fatal "Cannot find the path of the Kustomization" target "$t"
        patterns+=("${kpath#./}/")
    done
    overlap="$(printf '%s\n' "$changed" | while read -r f; do for p in "${patterns[@]}"; do [[ "$f" == "$p"* ]] && echo "$f"; done; done || true)"
    if [[ -n "$overlap" && "${usage_force:-}" != "true" ]]; then
        printf '%s\n' "$overlap"
        mise run //:log fatal "main moved under your test, re-test (or use --force)" branch "$usage_branch"
    fi
    mise run //:log info "Rebasing onto origin/main" branch "$usage_branch"
    git -C "$dir" rebase origin/main || { git -C "$dir" rebase --abort; mise run //:log fatal "Rebase failed, resolve it by hand" branch "$usage_branch"; }
fi

git_main pull --ff-only
before="$(git_main rev-parse HEAD)"
git_main merge --ff-only "$usage_branch"
git_main push origin main
sha="$(git_main rev-parse HEAD)"
mise run //:log info "Pushed" sha "$sha"

resume_hint() { for c in $clusters; do echo "  mise run //kube/clusters/$c:resume-ks flux-system flux-system, then each target"; done; }
declare -A unchanged=()
for c in $clusters; do
    if [[ -z "$(git_main diff --no-renames --name-only "$before" "$sha" -- kube/base/ kube/components/ "kube/clusters/$c/"{apps,components}/)" ]]; then
        unchanged["$c"]=yes
        mise run //:log info "Commit changes nothing in the artifact, skipping the wait" cluster "$c"
        continue
    fi
    mise run //:log info "Waiting for the artifact" cluster "$c" sha "$sha"
    for i in $(seq 0 59); do
        rev="$(kc "$c" get ocirepository -n flux-system flux-system -o jsonpath='{.status.artifact.metadata.org\.opencontainers\.image\.revision}' 2>/dev/null || true)"
        [[ "$rev" == *"$sha"* ]] && break
        ready="$(kc "$c" get ocirepository -n flux-system flux-system -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || true)"
        if [[ "$ready" == "False" ]]; then
            resume_hint
            mise run //:log fatal "OCIRepository went Ready=False, left suspended" cluster "$c"
        fi
        ci="$(fjo run list --commit "$sha" --workflow oci-push.yaml -R Exikle/home-infra --json status -q '.[0].status' 2>/dev/null || true)"
        if [[ "$ci" == "failure" || "$ci" == "cancelled" ]]; then
            resume_hint
            mise run //:log fatal "Push OCI Artifact run did not succeed, left suspended" status "$ci" sha "$sha"
        fi
        (( i % 6 == 0 )) && mise run "//kube/clusters/$c:sync-flux" ocirepo flux-system
        sleep 15
    done
    if [[ "$rev" != *"$sha"* ]]; then
        resume_hint
        mise run //:log fatal "Timed out after 15 minutes, left suspended" cluster "$c" sha "$sha"
    fi
    mise run //:log info "Artifact carries the commit" cluster "$c"
done

# Resume the tested Kustomizations.
declare -A resumed=()
resume_recovery() {
    local code="$1" failed="${2:-}" cluster root target nsks
    if [[ -n "$failed" ]]; then
        printf 'The resume command failed for %s. Check whether it is still suspended before retrying.\n' "$failed"
    fi
    printf 'Run the pending resume commands in this order.\n'
    printf 'Before resuming a target that uses an ExternalArtifact, wait until its artifact carries %s.\n' "$sha"
    for cluster in $clusters; do
        root="$cluster:flux-system/flux-system"
        [[ "${resumed[$root]:-}" == yes ]] || printf '  mise run //kube/clusters/%s:resume-ks flux-system flux-system\n' "$cluster"
    done
    for target in "${targets[@]}"; do
        nsks="${target#*:}"
        [[ "$nsks" == flux-system/flux-system || "${resumed[$target]:-}" == yes ]] && continue
        printf '  mise run //kube/clusters/%s:resume-ks %q %q\n' "${target%%:*}" "${nsks%/*}" "${nsks#*/}"
    done
    exit "$code"
}

for c in $clusters; do
    mise run "//kube/clusters/$c:resume-ks" flux-system flux-system || resume_recovery 2 "$c:flux-system/flux-system" >&2
    resumed["$c:flux-system/flux-system"]=yes
    for t in "${targets[@]}"; do
        [[ "${t%%:*}" == "$c" ]] || continue
        nsks="${t#*:}"
        if ! src="$(kc "$c" get kustomization -n "${nsks%/*}" "${nsks#*/}" --request-timeout=5s -o jsonpath='{.spec.sourceRef.kind}/{.spec.sourceRef.namespace}/{.spec.sourceRef.name}')" \
            || [[ ! "$src" =~ ^[^/]+/[^/]*/[^/]+$ ]]; then
            printf 'Could not read the source for %s. Left it suspended.\n' "$t" >&2
            resume_recovery 2 >&2
        fi
        if [[ "$src" == ExternalArtifact/* && "${unchanged[$c]:-}" != yes ]]; then
            ean="${src#ExternalArtifact/}"; ens="${ean%%/*}"; ean="${ean#*/}"; ens="${ens:-${nsks%/*}}"
            rev=""
            deadline=$((SECONDS + 180))
            for ((i = 0; i < 36 && SECONDS < deadline; i++)); do
                rev="$(kc "$c" get externalartifact -n "$ens" "$ean" --request-timeout=5s -o jsonpath='{.status.artifact.metadata.org\.opencontainers\.image\.revision}' 2>/dev/null)" || rev=""
                [[ "$rev" == *"$sha"* ]] && break
                sleep 5 || resume_recovery 2 >&2
            done
            if [[ "$rev" != *"$sha"* ]]; then
                printf 'Timed out waiting for ExternalArtifact %s to carry %s (last revision: %s). Left %s suspended.\n' \
                    "$ens/$ean" "$sha" "${rev:-unknown}" "$t" >&2
                resume_recovery 1 >&2
            fi
            mise run //:log info "ExternalArtifact carries the commit" cluster "$c" artifact "$ens/$ean" || resume_recovery 2 >&2
        fi
        mise run "//kube/clusters/$c:resume-ks" "${nsks%/*}" "${nsks#*/}" || resume_recovery 2 "$t" >&2
        resumed["$t"]=yes
    done
done

cd "$main"
mise run //:wt:rm "$usage_branch"
if git_main ls-remote --exit-code --heads origin "$usage_branch" >/dev/null 2>&1; then
    git_main push origin --delete "$usage_branch"
fi
mise run //:log info "Landed" branch "$usage_branch" sha "$sha"
