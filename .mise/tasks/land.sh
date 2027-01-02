#!/usr/bin/env bash
#MISE description="Land a tested branch: rebase and push it, or squash-merge its PR with --pr, wait for the Flux artifact, resume, remove the worktree"
#MISE confirm={ message = "Land {{ usage.branch }} on main? Run this only after the live deployment was confirmed.", default = "no" }
#USAGE arg "<branch>" help="Branch name, <type>/<slug>"
#USAGE arg "<target>" var=#true help="Tested Kustomization, <cluster>:<ns>/<ks>"
#USAGE flag "--remove <ks>" var=#true help="Object that the branch removes or renames, as land prints it, with its owner after the @"
#USAGE flag "--force" help="Land even if main moved under the tested Kustomizations"
#USAGE flag "--pr <number>" help="Squash-merge this PR of the branch instead of pushing the commits"
set -euo pipefail
: "${usage_branch:?}" "${usage_target:?}"
[[ -z "${usage_pr+set}" || "$usage_pr" =~ ^[1-9][0-9]*$ ]] || mise run //:log fatal "--pr needs a PR number" pr "$usage_pr"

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
if [[ -n "${usage_pr:-}" ]]; then
    tested="$(git_main rev-parse "$usage_branch")"
    pr="$(fjo api "repos/Exikle/home-infra/pulls/$usage_pr")" || mise run //:log fatal "Could not read the PR, nothing was merged" pr "$usage_pr"
    problem="$(jq -er --arg branch "$usage_branch" --arg head "$tested" '
        if .state != "open" then "The PR is not open"
        elif .draft then "The PR is a draft"
        elif .base.ref != "main" then "The PR does not target main"
        elif .head.repo_id == null or .head.repo_id != .base.repo_id then "The PR comes from a fork"
        elif .head.ref != $branch then "The PR is for another branch"
        elif .head.sha != $head then "The PR head is not the local commit, push it and wait for the checks"
        elif (.body // "" | contains("⛔")) then "The PR has a hold note"
        elif .title | test("^[a-z]+(\\([^()]+\\))?!?: ") | not then "The PR title is not a conventional commit subject"
        else "" end' <<<"$pr")" || mise run //:log fatal "Could not read the PR, nothing was merged" pr "$usage_pr"
    [[ -z "$problem" ]] || mise run //:log fatal "$problem, nothing was merged" pr "$usage_pr"
    # Forgejo cannot pin main for the merge. Only a suspended target is safe from a push that lands just before it.
    for t in "${targets[@]}"; do
        nsks="${t#*:}"
        paused="$(kc "${t%%:*}" get kustomization -n "${nsks%/*}" "${nsks#*/}" --ignore-not-found --request-timeout=5s -o jsonpath='{.metadata.name}/{.spec.suspend}')" \
            || mise run //:log fatal "Could not read the Kustomization, nothing was merged" target "$t"
        if [[ -z "$paused" ]]; then
            mise run //:log warn "Not in the cluster yet, so it starts as soon as it is on main. Check the name and the cluster" target "$t"
        elif [[ "$paused" != */true ]]; then
            mise run //:log fatal "The target is not suspended, nothing was merged. Run test-ks first" target "$t"
        fi
    done
    # The commit hooks run these on the branch, but no server check does, and the title becomes the commit subject.
    title="$(jq -r .title <<<"$pr")"
    mise exec -- hk util check-conventional-commit <(printf '%s\n' "$title") \
        || mise run //:log fatal "The PR title is not a conventional commit subject, nothing was merged" pr "$usage_pr"
    fork="$(git_main merge-base "$tested" origin/main)"
    scan=(--text --remerge-diff "$fork..$tested")
    # gitleaks exits 0 when its git log fails or prints a warning halfway, so run the same log first.
    unread="$(git_main log -p -U0 "${scan[@]}" 2>&1 >/dev/null)" && [[ -z "$unread" ]] \
        || mise run //:log fatal "git cannot read every change for the secret scan, nothing was merged" error "$unread"
    # git shows no changes for a merge of three or more parents.
    unscanned="$(git_main rev-list --abbrev-commit --min-parents=3 "$fork..$tested")"
    [[ -z "$unscanned" ]] || mise run //:log fatal "A merge commit has more than two parents, so the secret scan cannot read it, nothing was merged" commits "$unscanned"
    # Scan from the main checkout, and disregard allow comments, so that the branch cannot loosen its own scan.
    (cd "$main" && mise exec -- gitleaks git --redact --no-banner --ignore-gitleaks-allow --log-opts="${scan[*]}" .) \
        || mise run //:log fatal "The secret scan failed, nothing was merged" dir "$dir"
    (cd "$dir" && mise exec -- hk check --from-ref "$fork" --to-ref "$tested") \
        || mise run //:log fatal "The format and lint checks failed, nothing was merged" dir "$dir"
    fjo pr checks "$usage_pr" --required --match-head-commit "$tested" -R Exikle/home-infra \
        || mise run //:log fatal "The required checks are not green, nothing was merged" pr "$usage_pr"
    git_main pull --ff-only && [[ "$(git_main rev-parse HEAD)" == "$(git_main rev-parse origin/main)" ]] \
        || mise run //:log fatal "The main checkout does not match origin/main, nothing was merged" dir "$main"
fi

# Set overlap to the files that changed between two commits and belong to what was tested.
find_overlap() {
    local changed gone patterns shared whole t c other nsks found ksfile kpath app
    changed="$(git_main diff --no-renames --name-only "$1" "$2")"
    # Git carries an edit on main along to the new place of a file that the branch moved.
    gone="$(git_main diff --no-renames --diff-filter=D --name-only "$base" "$usage_branch" -- kube/)"
    patterns=(kube/components/)
    shared=flux-system
    whole=""
    for t in "${targets[@]}"; do
        c="${t%%:*}"; nsks="${t#*:}"
        shared+="|${nsks%/*}"
        patterns+=("kube/clusters/$c/flux/" "kube/clusters/$c/apps/kustomization.yaml" "kube/clusters/$c/apps/${nsks%/*}/kustomization.yaml" "kube/apps/flux-system/flux-instance/$c/" kube/apps/flux-system/flux-instance/base/helmrelease.yaml)
        if [[ "$nsks" == flux-system/flux-system || "$nsks" == flux-system/base ]]; then
            patterns+=("kube/clusters/$c/apps/")
            other=artemis; [[ "$c" != artemis ]] || other=frostlink
            whole+="${whole:+ }$other"
            continue
        fi
        found="$(find "$dir/kube/apps/${nsks%/*}"/*/ks.yaml "$dir/kube/apps/${nsks%/*}"/*/"$c"/ks.yaml -print0 2>/dev/null \
            | xargs -0 -r yq -r "select(.kind == \"Kustomization\" and .metadata.name == \"${nsks#*/}\" and .spec.path) | filename + \" \" + .spec.path" \
            | head -1 || true)"
        [[ -n "$found" ]] || mise run //:log fatal "Cannot find the path of the Kustomization" target "$t"
        ksfile="${found% *}"; kpath="${found##* }"
        kpath="${kpath//\$\{CLUSTER\}/$c}"
        ksfile="${ksfile#"$dir"/}"
        app="${ksfile%"${ksfile#kube/apps/*/*/}"}"
        patterns+=("$ksfile" "${app}base/" "${app}$c/ks-patch" "${kpath#./}/")
    done
    # check-kube-menus.py keeps each app in its own kube/apps/<ns>/<app>/.
    # Above those folders, the list of another namespace cannot change what was tested.
    overlap="$(printf '%s\n' "$changed" | while read -r f; do
        if [[ "$f" =~ ^kube/apps/(($shared)/)?[^/]+$ ]] || grep -qxF -- "$f" <<<"$gone"; then echo "$f"; continue; fi
        for p in "${patterns[@]}"; do [[ "$f" == "$p"* ]] && echo "$f" && continue 2; done
        # The root and base reach every app, but not the folders of the other cluster.
        for other in $whole; do [[ "$f" == kube/apps/* && ! "$f" =~ ^kube/apps/[^/]+/[^/]+/$other/ ]] && echo "$f" && break; done
    done || true)"
}

seen="$(git_main rev-parse origin/main)"
base="$(git_main merge-base "$usage_branch" origin/main)"

find_overlap "$base" "$seen"
if [[ -n "$overlap" && "${usage_force:-}" != "true" ]]; then
    printf '%s\n' "$overlap"
    mise run //:log fatal "main moved under your test, re-test (or use --force)" branch "$usage_branch"
fi
if [[ "$base" != "$seen" && -z "${usage_pr:-}" ]]; then
    mise run //:log info "Rebasing onto origin/main" branch "$usage_branch"
    git -C "$dir" rebase "$seen" || { git -C "$dir" rebase --abort; mise run //:log fatal "Rebase failed, resolve it by hand" branch "$usage_branch"; }
fi

# Flux or Helm deletes an object that leaves its owner, also after a rename or a move. Helm also installs a release again when its chart name, release name or namespace changes. So each one that holds data or makes other objects must be named.
listed() (
    tree="$(mktemp -d)" || return 1
    trap 'rm -rf "$tree"' EXIT
    out="$tree/render.yaml"
    git_main archive "$1" kube | tar -x -C "$tree" || return 1
    git -C "$tree" init -q || return 1
    for c in "$tree"/kube/clusters/*/apps/kustomization.yaml; do
        [[ -e "$c" ]] || continue
        c="${c%/apps/kustomization.yaml}"
        # flate leaves out CRDs unless --skip-kinds says otherwise. Now and then it prints nothing and still exits 0. A retry works.
        for _ in 1 2 3 4 5; do
            FLATE_ALLOW_MISSING_KINDS=Secret flate build all --no-progress --skip-kinds Secret --path "$c" >"$out" 2>"$tree/log" || { tail -5 "$tree/log" >&2; return 1; }
            [[ ! -s "$out" ]] || break
        done
        [[ -s "$out" ]] || return 1
        found="$(yq -N -o=json -I0 'select(.kind)' "$out" | jq -r --arg c "${c##*/}" '
            (.metadata.labels // {}) as $l
            | (["kustomize", "helm"] | map(. + ".toolkit.fluxcd.io/") | map(select($l[. + "name"])) | map("@" + ($l[. + "namespace"] // "-") + "/" + $l[. + "name"]) | first // "") as $owner
            | select($l["kustomize.toolkit.fluxcd.io/name"] == "base" or (.kind | test("^(Cluster|ClusterRepository|ClusterSecretStore|CustomResourceDefinition|Database|DatabaseRole|Dragonfly|ExternalSecret|Gateway|HelmRelease|Kustomization|Namespace|ObjectStore|Password|PersistentVolumeClaim|ResourceSet|ScheduledBackup|SnapshotPolicy|SnapshotSchedule|Zitadel.*)$")))
            | $c + ":" + (if .kind == "Kustomization" then "" else .kind + "/" end) + (.metadata.namespace // "-") + "/" + .metadata.name + $owner
                + (if .kind == "HelmRelease" then [(.spec.chart.spec | .url // .chart // empty | split("/") | last), (.spec // {} | to_entries | sort_by(.key)[] | select(.key | test("^(releaseName|storageNamespace|targetNamespace)$")) | .key + "=" + .value)] | map("#" + .) | join("") else "" end)')" || return 1
        printf '%s\n' "$found" | sort -u || return 1
    done
)
removes=()
eval "removes=(${usage_remove:-})"
# A direct push lands the rebased branch. A squash merge lands the branch together with what main got since it started.
lands="$usage_branch"
if [[ -n "${usage_pr:-}" ]]; then
    lands="$(git_main merge-tree --write-tree "$seen" "$usage_branch")" \
        || mise run //:log fatal "The branch does not merge with origin/main, nothing was merged" branch "$usage_branch"
fi
if ! was="$(listed "$seen")" || ! now="$(listed "$lands")"; then
    mise run //:log fatal "Could not list the objects, nothing was pushed" branch "$usage_branch"
fi
declare -A kept=()
while read -r object; do [[ -z "$object" ]] || kept["$object"]=yes; done < <(printf '%s\n' "$now" "${removes[@]}")
gone=()
while read -r object; do [[ -z "$object" || -n "${kept["$object"]:-}" ]] || gone+=("$object"); done <<<"$was"
if (( ${#gone[@]} )); then
    printf '%s\n' "${gone[@]}"
    mise run //:log fatal "The branch removes or renames these, moves them to another owner, or makes Helm install them again, and Flux or Helm can then delete them with their objects and data. Read app-structure.md, Remove an app and Rename or move an app. Then pass --remove for each" branch "$usage_branch"
fi

if [[ -n "${usage_pr:-}" ]]; then
    fjo pr merge "$usage_pr" --squash --subject "$title (#$usage_pr)" --match-head-commit "$tested" -R Exikle/home-infra \
        || mise run //:log fatal "The merge failed. Check whether the PR is merged before you retry" pr "$usage_pr"
    sha="$(fjo api "repos/Exikle/home-infra/pulls/$usage_pr" | jq -er 'select(.merged) | .merge_commit_sha')" \
        || mise run //:log fatal "Forgejo does not show the PR as merged, nothing was resumed" pr "$usage_pr"
    git_main pull --ff-only \
        || mise run //:log fatal "The PR is merged, but the main checkout did not update, nothing was resumed" sha "$sha"
    git_main merge-base --is-ancestor "$sha" HEAD \
        || mise run //:log fatal "The merge commit is not on main, nothing was resumed (renovate.md, To recover a lost commit)" sha "$sha"
    before="$(git_main rev-parse "$sha^")"
    find_overlap "$seen" "$before"
    if [[ -n "$overlap" && "${usage_force:-}" != "true" ]]; then
        printf '%s\n' "$overlap"
        mise run //:log fatal "The PR is merged, but main moved under your test just before. Check new targets now, they are not suspended. The others are: test main, then resume them" sha "$sha"
    fi
else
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
fi
mise run //:log info "On main" sha "$sha"

resume_hint() { for c in $clusters; do echo "  mise run //kube/clusters/$c:resume-ks <ns> <ks> for each target, after the root and base applied $sha or a later commit"; done; }
declare -A unchanged=()
for c in $clusters; do
    other=artemis; [[ "$c" != artemis ]] || other=frostlink
    if [[ -z "$(git_main diff --no-renames --name-only "$before" "$sha" -- kube/apps/ kube/components/ "kube/clusters/$c/"{apps,flux}/ ":(exclude,glob)kube/apps/*/*/$other/**")" ]]; then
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
            mise run //:log fatal "OCIRepository went Ready=False, nothing was resumed" cluster "$c"
        fi
        ci="$(fjo run list --commit "$sha" --workflow oci-push.yaml -R Exikle/home-infra --json status -q '.[0].status' 2>/dev/null || true)"
        if [[ "$ci" == "failure" || "$ci" == "cancelled" ]]; then
            resume_hint
            mise run //:log fatal "Push OCI Artifact run did not succeed, nothing was resumed" status "$ci" sha "$sha"
        fi
        (( i % 6 == 0 )) && mise run "//kube/clusters/$c:sync-flux" ocirepo flux-system
        sleep 15
    done
    if ! carries "$rev"; then
        resume_hint
        mise run //:log fatal "Timed out after 15 minutes, nothing was resumed" cluster "$c" sha "$sha"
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
    printf 'Before resuming a target that uses an ExternalArtifact, wait until its artifact carries %s or a later commit that contains it.\n' "$sha"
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
                printf '%s was suspended by another session. Did not resume the targets.\n' "$c:flux-system/$parent" >&2
                resume_recovery 1 >&2
            fi
            mise run "//kube/clusters/$c:resume-ks" flux-system "$parent" || resume_recovery 2 "$c:flux-system/$parent" >&2
        fi
        if ! wait_applied "$c" "$parent"; then
            printf 'Timed out waiting for %s to apply the current artifact. Did not resume the targets.\n' "$c:flux-system/$parent" >&2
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
            printf 'Could not read the source for %s. Did not resume it.\n' "$t" >&2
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
                printf 'Timed out waiting for ExternalArtifact %s to carry %s (last revision: %s). Did not resume %s.\n' \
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
mise run //:wt:rm "$usage_branch" ${usage_pr:+--pr "$usage_pr"}
if git_main ls-remote --exit-code --heads origin "$usage_branch" >/dev/null 2>&1; then
    if [[ -z "${usage_pr:-}" ]]; then
        git_main push origin --delete "$usage_branch"
    # A plain branch delete closes every open PR that uses the branch.
    elif ! fjo api "repos/Exikle/home-infra/pulls?state=open&limit=50" --paginate --slurp \
        | jq -e --arg branch "$usage_branch" 'all(.[][]; .head.ref != $branch and .base.ref != $branch)' >/dev/null; then
        mise run //:log warn "Kept the remote branch, another open PR uses it or the PRs could not be read" branch "$usage_branch"
    else
        git_main push --force-with-lease="refs/heads/$usage_branch:$tested" origin --delete "$usage_branch" \
            || mise run //:log warn "Kept the remote branch, it has commits that the PR did not merge" branch "$usage_branch"
    fi
fi
mise run //:log info "Landed" branch "$usage_branch" sha "$sha"
