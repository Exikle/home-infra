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
is_target() { [[ " ${targets[*]} " == *" $1 "* ]]; }
carries() {
    local have="${1##*:}"
    [[ "$have" != "$sha" ]] || return 0
    [[ "$have" =~ ^[0-9a-f]{40}$ ]] || return 1
    git_main cat-file -e "$have" 2>/dev/null || git_main fetch -q origin || return 1
    git_main merge-base --is-ancestor "$sha" "$have" 2>/dev/null
}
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

# A paused parent that is not a target belongs to another session.
for c in $clusters; do
    for parent in flux-system base; do
        paused="$(kc "$c" get kustomization -n flux-system "$parent" --request-timeout=5s -o jsonpath='{.spec.suspend}')" \
            || mise run //:log fatal "Could not read the Kustomization, nothing was pushed" cluster "$c" ks "flux-system/$parent"
        [[ "$paused" != true ]] || is_target "$c:flux-system/$parent" \
            || mise run //:log fatal "Suspended by another session, nothing was pushed. Wait for it, or resume it if it is yours" cluster "$c" ks "flux-system/$parent"
    done
done

git_main fetch origin
base="$(git_main merge-base "$usage_branch" origin/main)"
if [[ "$base" != "$(git_main rev-parse origin/main)" ]]; then
    changed="$(git_main diff --no-renames --name-only "$base" origin/main)"
    patterns=(kube/base/ kube/components/)
    for t in "${targets[@]}"; do
        c="${t%%:*}"; nsks="${t#*:}"
        patterns+=("kube/clusters/$c/components/" "kube/clusters/$c/apps/flux-system/base/")
        if [[ "$nsks" == flux-system/flux-system ]]; then
            patterns+=("kube/clusters/$c/apps/")
            continue
        fi
        found="$(find "$dir/kube/clusters/$c/apps/${nsks%/*}" "$dir/kube/base/${nsks%/*}" -name ks.yaml -print0 2>/dev/null \
            | xargs -0 -r yq -r "select(.kind == \"Kustomization\" and .metadata.name == \"${nsks#*/}\" and .spec.path) | filename + \" \" + .spec.path" \
            | head -1 || true)"
        [[ -n "$found" ]] || mise run //:log fatal "Cannot find the path of the Kustomization" target "$t"
        ksfile="${found% *}"; kpath="${found##* }"
        kpath="${kpath//\$\{CLUSTER\}/$c}"
        patterns+=("${ksfile#"$dir"/}" "${kpath#./}/")
    done
    overlap="$(printf '%s\n' "$changed" | while read -r f; do for p in "${patterns[@]}"; do [[ "$f" == "$p"* ]] && echo "$f"; done; done || true)"
    if [[ -n "$overlap" && "${usage_force:-}" != "true" ]]; then
        printf '%s\n' "$overlap"
        mise run //:log fatal "main moved under your test, re-test (or use --force)" branch "$usage_branch"
    fi
    mise run //:log info "Rebasing onto origin/main" branch "$usage_branch"
    git -C "$dir" rebase origin/main || { git -C "$dir" rebase --abort; mise run //:log fatal "Rebase failed, resolve it by hand" branch "$usage_branch"; }
fi

# The rebase above re-signs commits, so check after it.
head="$(git_main rev-parse "$usage_branch")"
signatures="$(git_main log --format='%G? %h %s' "origin/main..$head")"
unsigned="$(grep -v '^G ' <<<"$signatures" || true)"
if [[ -n "$unsigned" ]]; then
    printf '%s\n' "$unsigned"
    mise run //:log fatal "Commits without a good signature, nothing was pushed. Unlock 1Password, then run git rebase --force-rebase --gpg-sign $(git_main merge-base "$head" origin/main) in the worktree" dir "$dir"
fi

git_main pull --ff-only
before="$(git_main rev-parse HEAD)"
git_main merge --ff-only "$head"
git_main push origin main
sha="$(git_main rev-parse HEAD)"
mise run //:log info "Pushed" sha "$sha"

resume_hint() { for c in $clusters; do echo "  mise run //kube/clusters/$c:resume-ks <ns> <ks> for each target, after the root and base applied $sha or a later commit"; done; }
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
        carries "$rev" && break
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
    if ! carries "$rev"; then
        resume_hint
        mise run //:log fatal "Timed out after 15 minutes, left suspended" cluster "$c" sha "$sha"
    fi
    mise run //:log info "Artifact carries the commit" cluster "$c"
done

# Resume the tested Kustomizations.
declare -A resumed=()
resume_recovery() {
    local code="$1" failed="${2:-}" cluster parent target nsks
    if [[ -n "$failed" ]]; then
        printf 'The resume command failed for %s. Check whether it is still suspended before retrying.\n' "$failed"
    fi
    printf 'Before resuming any target, wait until flux-system and base in its cluster are Ready and their lastAppliedRevision equals .status.artifact.revision of the flux-system OCIRepository.\n'
    printf 'If either one is suspended and you did not suspend it, leave it alone and wait.\n'
    printf 'Run the pending resume commands in this order.\n'
    printf 'Before resuming a target that uses an ExternalArtifact, wait until its artifact carries %s.\n' "$sha"
    for cluster in $clusters; do
        for parent in flux-system base; do
            ! is_target "$cluster:flux-system/$parent" || [[ "${resumed[$cluster:flux-system/$parent]:-}" == yes ]] \
                || printf '  mise run //kube/clusters/%s:resume-ks flux-system %s\n' "$cluster" "$parent"
        done
    done
    for target in "${targets[@]}"; do
        nsks="${target#*:}"
        [[ "$nsks" == flux-system/flux-system || "$nsks" == flux-system/base || "${resumed[$target]:-}" == yes ]] && continue
        printf '  mise run //kube/clusters/%s:resume-ks %q %q\n' "${target%%:*}" "${nsks%/*}" "${nsks#*/}"
    done
    exit "$code"
}

# A target resumed before its owner applied the commit runs its old spec.
wait_applied() {
    local c="$1" name="$2" want state suspend generation observed ready applied i deadline=$((SECONDS + 300))
    for ((i = 0; i < 60 && SECONDS < deadline; i++)); do
        want="$(kc "$c" get ocirepository -n flux-system flux-system --request-timeout=5s -o jsonpath='{.status.artifact.revision}' 2>/dev/null)" || want=""
        state="$(kc "$c" get kustomization -n flux-system "$name" --request-timeout=5s -o jsonpath='{.spec.suspend}/{.metadata.generation}/{.status.observedGeneration}/{.status.conditions[?(@.type=="Ready")].status}/{.status.lastAppliedRevision}' 2>/dev/null)" || state=""
        IFS=/ read -r suspend generation observed ready applied <<<"$state"
        [[ -n "$want" && "$suspend" != true && "$generation" == "$observed" && "$ready" == True && "$applied" == "$want" ]] && return 0
        sleep 5 || return 1
    done
    return 1
}

for c in $clusters; do
    for parent in flux-system base; do
        if [[ "$(kc "$c" get kustomization -n flux-system "$parent" --request-timeout=5s -o jsonpath='{.spec.suspend}' 2>/dev/null)" == true ]]; then
            if ! is_target "$c:flux-system/$parent"; then
                printf '%s was suspended by another session. Left the targets suspended.\n' "$c:flux-system/$parent" >&2
                resume_recovery 1 >&2
            fi
            mise run "//kube/clusters/$c:resume-ks" flux-system "$parent" || resume_recovery 2 "$c:flux-system/$parent" >&2
        fi
        if ! wait_applied "$c" "$parent"; then
            printf 'Timed out waiting for %s to apply the current artifact. Left the targets suspended.\n' "$c:flux-system/$parent" >&2
            resume_recovery 1 >&2
        fi
        resumed["$c:flux-system/$parent"]=yes
    done
    for t in "${targets[@]}"; do
        [[ "${t%%:*}" == "$c" ]] || continue
        [[ "${resumed[$t]:-}" != yes ]] || continue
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
                carries "$rev" && break
                sleep 5 || resume_recovery 2 >&2
            done
            if ! carries "$rev"; then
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
