#!/usr/bin/env python3
"""Test the PR mode, the moved-main check, the rule it relies on, the signature check, the post-push resume block and the clusters that oci-push picks offline with `python3 scripts/test-land.py`.

The first run in a new checkout downloads the packages of hooks/python."""

from pathlib import Path
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import tomllib
import unittest


MISE = Path(__file__).resolve().parents[1] / ".mise"
LAND = (MISE / "tasks/land.sh").read_text()
TASKS = tomllib.loads((MISE / "config.toml").read_text())["tasks"]
PR_ARG = next(line for line in LAND.splitlines() if "usage_pr+set" in line)
KC = next(line for line in LAND.splitlines() if line.startswith("kc()"))
CARRIES = LAND[LAND.index("is_target() {"):LAND.index('\nclusters="$(')]
PRECHECK = LAND[LAND.index("# A paused parent"):LAND.index("\ngit_main fetch origin\n")]
MOVED = LAND[LAND.index("# Set overlap"):LAND.index('\nif [[ -n "${usage_pr:-}" ]]; then\n    fjo pr merge')]
SIGNED = LAND[LAND.index("    # The rebase above"):LAND.index('\n    sha="$(git_main rev-parse HEAD)"')]
TO_MAIN = LAND[LAND.index("git_main fetch origin\n"):LAND.index('\nmise run //:log info "On main"')]
CLEANUP = LAND[LAND.index('cd "$main"\n'):]
ARTIFACT = LAND[LAND.index("declare -A unchanged=()"):LAND.index("    fi\n", LAND.index("declare -A unchanged=()"))] + "    fi\ndone"
RESUME_START = "# Resume the tested Kustomizations."
RESUME = LAND[LAND.index(RESUME_START):LAND.index('\ncd "$main"')]

# Only run the resume block. Trace stub calls on FD 3 so command substitution
# captures only the values that kubectl would return.
STUBS = r"""
exec 3>&1
main=/unused
scenario="$1"
clusters="$2"
targets=()
for cluster in $clusters; do
    case "$scenario" in
        root_failure|root_suspended) targets+=("$cluster:flux-system/flux-system") ;;
        base_suspended) targets+=("$cluster:flux-system/base") ;;
    esac
    targets+=("$cluster:apps/demo-config" "$cluster:apps/other")
done
sha=0123456789abcdef0123456789abcdef01234567
later=89abcdef0123456789abcdef0123456789abcdef
declare -A unchanged=()
declare -A woken=()

git_main() {
    case "$1" in
        cat-file|fetch) return 0 ;;
        merge-base) [[ "$3" == "$sha" && "$4" == "$later" ]] ;;
        *) return 99 ;;
    esac
}

parent_state() {
    local suspend="" applied=main@sha256:new observed=2
    case "$scenario:$2" in
        root_failure:flux-system|root_suspended:flux-system|base_suspended:base|root_foreign:flux-system|base_foreign:base)
            [[ -n "${woken[$1:$2]:-}" ]] || suspend=true ;;
        root_stale:flux-system|base_stale:base) applied=main@sha256:old ;;
        base_old_spec:base) observed=1 ;;
    esac
    if [[ "$3" == "jsonpath={.spec.suspend}" ]]; then
        printf '%s' "$suspend"
    else
        printf '%s/2/%s/True/%s' "$suspend" "$observed" "$applied"
    fi
}

kubectl() {
    [[ "$scenario" != parent_unreadable ]] || return 1
    [[ "$1" == --context && " $clusters " == *" $2 "* && "$3" == get && "$5" == -n ]] || return 99
    printf 'get %s %s/%s %s\n' "$2" "$6" "$7" "$4" >&3
    case "$4:$7" in
        ocirepository:flux-system) printf 'main@sha256:new' ;;
        kustomization:flux-system|kustomization:base) parent_state "$2" "$7" "${!#}" ;;
        kustomization:demo-config)
            case "$scenario" in
                source_failure) return 1 ;;
                empty_source) printf '//'; return ;;
            esac
            if [[ "$2" == artemis ]]; then
                printf 'ExternalArtifact//demo'
            else
                printf 'ExternalArtifact/artifacts/demo'
            fi
            ;;
        kustomization:other)
            printf 'OCIRepository/flux-system/flux-system'
            ;;
        externalartifact:demo)
            case "$scenario" in
                timeout) printf 'main@sha1:stale' ;;
                artifact_read_failure) printf 'main@sha1:%s' "$sha"; return 1 ;;
                later_commit) printf 'main@sha1:%s' "$later" ;;
                unrelated_commit) printf 'main@sha1:%s' "${later//8/7}" ;;
                *) printf 'main@sha1:%s' "$sha" ;;
            esac
            ;;
        *) return 99 ;;
    esac
}

flux() {
    printf 'resume %s %s/%s\n' "$1" "$2" "$3" >&3
    woken["$1:$3"]=yes
    [[ "$scenario:$3" != resume_failure:demo-config && "$scenario:$3" != root_failure:flux-system ]]
}

mise() {
    local cluster
    case "$1:$2" in
        run://:log) [[ "$3" != fatal ]] || { printf '%s\n' "$*" >&2; return 1; } ;;
        "run://kube/clusters/"*":resume-ks")
            cluster="${2#//kube/clusters/}"
            cluster="${cluster%:resume-ks}"
            [[ " $clusters " == *" $cluster "* ]] || return 99
            flux "$cluster" "$3" "$4"
            ;;
        *) return 99 ;;
    esac
}

sleep() { [[ "$1" == 5 ]]; }
"""


class LandResumeTests(unittest.TestCase):
    def run_resume(self, scenario, clusters="artemis", block=RESUME):
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", "\n".join((STUBS, KC, CARRIES, block)),
             "test-land", scenario, clusters],
            capture_output=True, text=True, timeout=10, env={},
        )

    def test_ready_checks_root_and_base_then_resumes_targets(self):
        for cluster, source_ns in (("artemis", "apps"), ("frostlink", "artifacts")):
            with self.subTest(cluster=cluster):
                result = self.run_resume("ready", cluster)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), [
                    f"get {cluster} flux-system/flux-system kustomization",
                    f"get {cluster} flux-system/flux-system ocirepository",
                    f"get {cluster} flux-system/flux-system kustomization",
                    f"get {cluster} flux-system/base kustomization",
                    f"get {cluster} flux-system/flux-system ocirepository",
                    f"get {cluster} flux-system/base kustomization",
                    f"get {cluster} apps/demo-config kustomization",
                    f"get {cluster} {source_ns}/demo externalartifact",
                    f"resume {cluster} apps/demo-config",
                    f"get {cluster} apps/other kustomization",
                    f"resume {cluster} apps/other",
                ])

    def resumes(self, result):
        return [line for line in result.stdout.splitlines() if line.startswith("resume ")]

    def test_suspended_owner_is_resumed_before_the_targets(self):
        for scenario, owner in (("root_suspended", "flux-system"), ("base_suspended", "base")):
            with self.subTest(scenario=scenario):
                result = self.run_resume(scenario)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.resumes(result), [
                    f"resume artemis flux-system/{owner}",
                    "resume artemis apps/demo-config",
                    "resume artemis apps/other",
                ])

    def test_owner_paused_by_another_session_is_left_alone(self):
        for scenario, owner in (("root_foreign", "flux-system"), ("base_foreign", "base")):
            with self.subTest(scenario=scenario):
                result = self.run_resume(scenario)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(self.resumes(result), [])
                self.assertIn(f"artemis:flux-system/{owner} was suspended by another session", result.stderr)
                self.assertNotIn("resume-ks flux-system", result.stderr)

    def test_precheck_stops_before_the_push(self):
        for scenario, code in (("ready", 0), ("root_suspended", 0), ("base_suspended", 0),
                               ("root_foreign", 1), ("base_foreign", 1), ("parent_unreadable", 1)):
            with self.subTest(scenario=scenario):
                result = self.run_resume(scenario, "artemis frostlink", PRECHECK)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual("nothing was pushed" in result.stderr, code == 1)

    def test_owner_that_did_not_apply_leaves_targets_suspended(self):
        for scenario, owner in (("root_stale", "flux-system"), ("base_stale", "base"),
                                ("base_old_spec", "base")):
            with self.subTest(scenario=scenario):
                result = self.run_resume(scenario)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(self.resumes(result), [])
                self.assertIn(f"Timed out waiting for artemis:flux-system/{owner}", result.stderr)
                self.assertIn("wait until flux-system and base in its cluster are Ready", result.stderr)
                self.assertIn("mise run //kube/clusters/artemis:resume-ks apps demo-config", result.stderr)

    def test_later_commit_counts_only_when_it_contains_ours(self):
        self.assertEqual(self.run_resume("later_commit").returncode, 0)
        self.assertEqual(self.run_resume("unrelated_commit").returncode, 1)

    def test_timeout_leaves_targets_suspended_and_prints_resume_command(self):
        for scenario in ("timeout", "artifact_read_failure"):
            with self.subTest(scenario=scenario):
                result = self.run_resume(scenario, "frostlink")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout.count("externalartifact"), 36)
                self.assertEqual(self.resumes(result), [])
                self.assertNotIn("apps/other", result.stdout)
                self.assertIn("Did not resume frostlink:apps/demo-config.", result.stderr)
                self.assertIn(
                    "mise run //kube/clusters/frostlink:resume-ks apps demo-config",
                    result.stderr,
                )

    def test_source_lookup_failure_leaves_target_suspended(self):
        for scenario in ("source_failure", "empty_source"):
            with self.subTest(scenario=scenario):
                result = self.run_resume(scenario)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(self.resumes(result), [])
                self.assertIn("Could not read the source for artemis:apps/demo-config", result.stderr)

    def test_failed_resume_stops_before_the_next_target(self):
        result = self.run_resume("resume_failure")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("resume artemis apps/demo-config", result.stdout)
        self.assertNotIn("apps/other", result.stdout)

    def test_first_target_failure_prints_all_pending_commands_in_order(self):
        for scenario, code in (("timeout", 1), ("source_failure", 2), ("resume_failure", 2)):
            with self.subTest(scenario=scenario):
                result = self.run_resume(scenario, "artemis frostlink")
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(
                    [line.strip() for line in result.stderr.splitlines()
                     if line.startswith("  mise run ")],
                    [
                        "mise run //kube/clusters/artemis:resume-ks apps demo-config",
                        "mise run //kube/clusters/artemis:resume-ks apps other",
                        "mise run //kube/clusters/frostlink:resume-ks apps demo-config",
                        "mise run //kube/clusters/frostlink:resume-ks apps other",
                    ],
                )
                self.assertIn(
                    "Before resuming a target that uses an ExternalArtifact, wait until "
                    "its artifact carries 0123456789abcdef0123456789abcdef01234567 or a later commit that contains it.",
                    result.stderr,
                )
                self.assertNotIn("resume frostlink", result.stdout)
                self.assertNotIn("apps/other", result.stdout)
                if scenario == "resume_failure":
                    self.assertIn("Check whether it is still suspended", result.stderr)

    def test_failed_root_resume_prints_both_roots_before_targets(self):
        result = self.run_resume("root_failure", "artemis frostlink")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.resumes(result), ["resume artemis flux-system/flux-system"])
        recovery = [line.strip() for line in result.stderr.splitlines()
                    if line.startswith("  mise run ")]
        self.assertEqual(recovery[:3], [
            "mise run //kube/clusters/artemis:resume-ks flux-system flux-system",
            "mise run //kube/clusters/frostlink:resume-ks flux-system flux-system",
            "mise run //kube/clusters/artemis:resume-ks apps demo-config",
        ])
        self.assertIn("Check whether it is still suspended", result.stderr)


# Add an unsigned commit to the branch during the pull, after the check has passed.
GIT_STUB = r"""
git_main() {
    case "$1" in
        pull) git -C "$main" update-ref "refs/heads/$usage_branch" \
            "$(git -C "$main" commit-tree -p "$usage_branch" -m late "$usage_branch^{tree}")" ;;
        push) echo pushed ;;
        *) git -C "$main" "$@" ;;
    esac
}
"""


class LandSignatureTests(unittest.TestCase):
    def test_check_runs_after_the_rebase(self):
        self.assertLess(LAND.index('git -C "$dir" rebase "$seen"'), LAND.index(SIGNED))

    def test_only_good_signatures_reach_the_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "GIT_CONFIG_NOSYSTEM": "1"}

            def run(*args):
                subprocess.run(args, cwd=tmp, env=env, check=True, capture_output=True, timeout=10)

            def read(ref):
                return subprocess.check_output(["git", "rev-parse", ref], cwd=tmp, env=env, text=True).strip()

            for key in ("known", "other"):
                run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{tmp}/{key}")
            Path(tmp, "signers").write_text("me@example.com " + Path(tmp, "known.pub").read_text())
            run("git", "init", "-q", "-b", "main")
            for name, value in (("user.name", "Me"), ("user.email", "me@example.com"), ("gpg.format", "ssh"),
                                ("gpg.ssh.allowedSignersFile", f"{tmp}/signers")):
                run("git", "config", name, value)
            run("git", "commit", "-q", "--allow-empty", "-m", "base")
            run("git", "update-ref", "refs/remotes/origin/main", "main")
            good, other, none = f"-S{tmp}/known", f"-S{tmp}/other", "--no-gpg-sign"

            def check(branch):
                run("git", "checkout", "-q", "--no-track", "-B", "main", "origin/main")
                script = "\n".join((f"main={tmp} dir={tmp} usage_branch={branch}", GIT_STUB,
                                    'mise() { printf "%s\\n" "$*" >&2; return 1; }', SIGNED))
                return subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env,
                                      capture_output=True, text=True, timeout=10)

            for number, (signs, code) in enumerate((((good,), 0), ((good, good), 0), ((none,), 1), ((other,), 1),
                                                    ((none, good), 1), ((good, none), 1))):
                with self.subTest(signs=signs):
                    run("git", "checkout", "-q", "--no-track", "-b", f"fix/{number}", "origin/main")
                    for sign in signs:
                        run("git", "commit", "-q", "--allow-empty", sign, "-m", "change")
                    tested, base = read("HEAD"), read("origin/main")
                    result = check(f"fix/{number}")
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertEqual("pushed" in result.stdout.splitlines(), code == 0)
                    self.assertEqual("nothing was pushed" in result.stderr, code == 1)
                    self.assertEqual(f"--gpg-sign {base} " in result.stderr, code == 1)
                    self.assertEqual(read("main"), base if code else tested)
            result = check("fix/missing")
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("pushed", result.stdout)


class LandMovedMainTests(unittest.TestCase):
    KS = {
        "kube/apps/media/own/ks.yaml": {"own": "./kube/apps/media/own/artemis"},
        "kube/clusters/artemis/flux/ks.yaml": {"base": "./kube/clusters/artemis/apps"},
        "kube/apps/media/shared/ks.yaml": {"shared": "./kube/apps/media/shared/${CLUSTER}/app",
                                           "second": "./kube/apps/media/shared/${CLUSTER}/second"},
        "kube/apps/media/split/artemis/ks.yaml": {"split": "./kube/apps/media/split/artemis"},
        "kube/apps/media/split/frostlink/ks.yaml": {"split": "./kube/apps/media/split/frostlink"},
        "kube/apps/cert-manager/issuers/ks.yaml": {"issuers": "./kube/apps/cert-manager/issuers/${CLUSTER}"},
    }

    def land(self, target, moved, *, force="", moved_from=None, branch_moves=None):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_AUTHOR_NAME": "Me", "GIT_AUTHOR_EMAIL": "me@example.com",
                   "GIT_COMMITTER_NAME": "Me", "GIT_COMMITTER_EMAIL": "me@example.com"}

            def run(*args):
                subprocess.run(args, cwd=tmp, env=env, check=True, capture_output=True, timeout=10)

            def commit(path, text):
                Path(tmp, path).parent.mkdir(parents=True, exist_ok=True)
                Path(tmp, path).write_text(text)
                run("git", "add", path)
                run("git", "commit", "-q", "-m", "change")

            run("git", "init", "-q", "-b", "main")
            commit("kube/apps/media/own/artemis/a.yaml", "moved: true\n")
            for path, specs in self.KS.items():
                commit(path, "---\n".join(f"kind: Kustomization\nmetadata:\n  name: {name}\nspec:\n  path: {spec_path}\n"
                                          for name, spec_path in specs.items()))
            run("git", "branch", "fix/tested")
            if branch_moves:
                old, new = branch_moves
                commit(f"{old}/artemis/a.yaml", "a: 1\nb: 1\nc: 1\n")
                commit(f"{old}/ks.yaml", Path(tmp, "kube/apps/media/shared/ks.yaml").read_text().replace("shared", "old"))
                commit("kube/apps/media/other/base/a.yaml", "a: 1\nb: 1\nc: 1\n")
                run("git", "checkout", "-q", "-B", "fix/tested")
                commit("kube/apps/media/other/base/a.yaml", "a: 1\nb: 1\nc: 2\n")
                Path(tmp, new).parent.mkdir(parents=True, exist_ok=True)
                run("git", "mv", old, new)
                run("git", "commit", "-q", "-m", "move")
                run("git", "checkout", "-q", "main")
            if moved_from:
                Path(tmp, moved_from).unlink()
                run("git", "add", moved_from)
            if branch_moves:
                commit(moved, "# changed on main\n" + Path(tmp, moved).read_text())
            else:
                commit(moved, "moved: true\n# changed on main\n" if not moved_from else "moved: true\n")
            run("git", "update-ref", "refs/remotes/origin/main", "main")
            run("git", "checkout", "-q", "fix/tested")
            script = "\n".join((
                f"main={tmp} dir={tmp} usage_branch=fix/tested usage_force={force}", f"targets=({target})",
                'git_main() { git -C "$main" "$@"; }',
                'mise() { printf "%s\\n" "$*" >&2; [[ "$3" != fatal ]]; }', 'flate() { echo "kind: x"; }', MOVED,
                'git -C "$dir" merge-base --is-ancestor origin/main HEAD'))
            return subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env,
                                  capture_output=True, text=True, timeout=10)

    def test_stops_only_when_main_changed_what_was_tested(self):
        root, base, shared, own, split = "flux-system/flux-system", "flux-system/base", "media/shared", "media/own", "media/split"
        apps, artemis, frostlink = "kube/apps", "kube/clusters/artemis", "kube/clusters/frostlink"
        for target, moved, stops in (
            (f"artemis:{own}", f"{apps}/media/own/artemis/a.yaml", True),
            (f"artemis:{own}", f"{apps}/media/own/base/a.yaml", True),
            (f"artemis:{own}", f"{apps}/media/own/ks.yaml", True),
            (f"artemis:{own}", f"{apps}/media/own/artemis2/a.yaml", False),
            (f"artemis:{own}", f"{apps}/media/own/frostlink/a.yaml", False),
            (f"artemis:{own}", f"{apps}/media/own2/base/a.yaml", False),
            (f"artemis:{own}", f"{apps}/media/other/artemis/a.yaml", False),
            (f"artemis:{own}", f"{apps}/media/other/ks.yaml", False),
            (f"artemis:{own}", f"{apps}/media/namespace.yaml", True),
            (f"artemis:{own}", f"{apps}/other/namespace.yaml", False),
            (f"artemis:{own}", f"{apps}/flux-system/artifactgenerator.yaml", True),
            (f"artemis:{own}", f"{apps}/flux-system/flux-instance/base/helmrelease.yaml", True),
            (f"artemis:{own}", f"{apps}/flux-system/flux-instance/base/prometheusrule.yaml", False),
            (f"artemis:{own}", f"{apps}/flux-system/flux-webhook/base/a.yaml", False),
            (f"artemis:{own}", f"{apps}/flux-system/flux-instance/artemis/values.yaml", True),
            (f"artemis:{own}", f"{apps}/flux-system/flux-instance/frostlink/values.yaml", False),
            (f"frostlink:{own}", f"{apps}/flux-system/flux-instance/frostlink/values.yaml", True),
            (f"frostlink:{shared}", f"{apps}/media/shared/frostlink/ks-patch.yaml", True),
            ("frostlink:media/second", f"{apps}/media/shared/frostlink/ks-patch-second.yaml", True),
            ("artemis:media/second", f"{apps}/media/shared/frostlink/ks-patch-second.yaml", False),
            (f"artemis:{own}", "kube/components/alerts/a.yaml", True),
            (f"artemis:{shared}", f"{apps}/media/shared/artemis/app/values.yaml", True),
            (f"artemis:{shared}", f"{apps}/media/shared/frostlink/app/values.yaml", False),
            (f"frostlink:{shared}", f"{apps}/media/shared/frostlink/app/values.yaml", True),
            (f"frostlink:{shared}", f"{apps}/media/shared/artemis/app/values.yaml", False),
            (f"frostlink:{shared}", f"{apps}/media/shared/base/app/a.yaml", True),
            (f"artemis:{shared} artemis:{own}", f"{apps}/media/shared/base/app/a.yaml", True),
            ("artemis:media/second", f"{apps}/media/shared/artemis/second/a.yaml", True),
            ("artemis:media/second", f"{apps}/media/shared/artemis/app/a.yaml", False),
            (f"artemis:{split}", f"{apps}/media/split/artemis/ks.yaml", True),
            (f"artemis:{split}", f"{apps}/media/split/frostlink/ks.yaml", False),
            (f"frostlink:{split}", f"{apps}/media/split/frostlink/ks.yaml", True),
            (f"frostlink:{split}", f"{apps}/media/split/artemis/a.yaml", False),
            (f"frostlink:{split}", f"{apps}/media/split/base/a.yaml", True),
            (f"artemis:{root}", f"{artemis}/apps/media/kustomization.yaml", True),
            (f"artemis:{root}", f"{frostlink}/apps/media/kustomization.yaml", False),
            (f"artemis:{root}", "README.md", False),
            (f"artemis:{root}", f"{artemis}/talos/a.yaml", False),
            (f"artemis:{root}", f"{apps}/other/app/base/a.yaml", True),
            (f"artemis:{root}", f"{apps}/other/app/ks.yaml", True),
            (f"artemis:{root}", f"{apps}/other/app/artemis/a.yaml", True),
            (f"artemis:{root}", f"{apps}/other/app/frostlink/a.yaml", False),
            (f"artemis:{base}", f"{apps}/other/app/base/a.yaml", True),
            (f"frostlink:{base}", f"{apps}/other/app/artemis/a.yaml", False),
            (f"artemis:{base} frostlink:{base}", f"{apps}/other/app/frostlink/a.yaml", True),
            (f"artemis:{base} frostlink:{own.replace('own', 'shared')}", f"{apps}/other/app/frostlink/a.yaml", False),
            (f"artemis:{base}", f"{artemis}/apps/other/kustomization.yaml", True),
            (f"artemis:{base}", f"{frostlink}/apps/other/kustomization.yaml", False),
            (f"artemis:{base}", f"{artemis}/flux/cluster-vars.yaml", True),
            (f"artemis:{shared}", f"{artemis}/flux/cluster-vars.yaml", True),
            (f"artemis:{shared}", f"{frostlink}/flux/cluster-vars.yaml", False),
            (f"artemis:{own}", f"{artemis}/apps/media/kustomization.yaml", True),
            (f"artemis:{own}", f"{artemis}/apps/other/kustomization.yaml", False),
            (f"artemis:{own}", f"{frostlink}/apps/media/kustomization.yaml", False),
            (f"artemis:{own}", f"{artemis}/flux/kustomization.yaml", True),
            (f"artemis:{own}", f"{frostlink}/flux/kustomization.yaml", False),
            (f"artemis:{own}", f"{artemis}/apps/kustomization.yaml", True),
            (f"artemis:{own}", f"{frostlink}/apps/kustomization.yaml", False),
            (f"artemis:{own}", f"{artemis}/apps/media2/kustomization.yaml", False),
            (f"artemis:{own} artemis:cert-manager/issuers", f"{artemis}/apps/media/kustomization.yaml", True),
            (f"artemis:{own} artemis:cert-manager/issuers", f"{artemis}/apps/cert-manager/kustomization.yaml", True),
            (f"artemis:{root} frostlink:{shared}", f"{apps}/media/shared/frostlink/app/values.yaml", True),
            (f"artemis:{own} frostlink:{shared}", f"{apps}/media/own/artemis/a.yaml", True),
        ):
            with self.subTest(target=target, moved=moved):
                result = self.land(target, moved)
                self.assertEqual(result.returncode, 1 if stops else 0, result.stderr)
                self.assertEqual("main moved under your test" in result.stderr, stops)
                self.assertEqual("Rebasing onto origin/main" in result.stderr, not stops)

    def test_checks_the_rebased_commits_before_a_direct_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_CONFIG_GLOBAL": "/dev/null",
                   **{f"GIT_{who}_{key}": "me@example.com" for who in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")}}

            def git(*args):
                subprocess.run(["git", "-C", tmp, *args], env=env, check=True, capture_output=True, timeout=10)

            def commit(files, *flags):
                for path, text in files.items():
                    Path(tmp, path).parent.mkdir(parents=True, exist_ok=True)
                    Path(tmp, path).write_text(text)
                git("add", "-A")
                git("commit", "-q", "-m", "x", *flags)

            lists, both = "kube/clusters/{}/apps/kustomization.yaml", LandVanishedTests.objects("Service", "Database")
            held = "kube/clusters/artemis/apps/b.yaml"
            git("init", "-q", "-b", "main")
            commit({held: both, **{lists.format(c): "namespace: ns\nresources: [b.yaml]\n" for c in ("artemis", "frostlink")},
                    "kube/clusters/frostlink/apps/b.yaml": LandVanishedTests.objects("Service"),
                    "kube/apps/media/own/ks.yaml": "kind: Kustomization\nmetadata:\n  name: own\nspec:\n  path: ./kube/apps/media/own/artemis\n"})
            git("checkout", "-q", "-b", "side")
            commit({"side.md": "x"})
            git("checkout", "-q", "-b", "fix/tested", "main")
            commit({held: LandVanishedTests.objects("Service")})
            git("merge", "-q", "--no-commit", "--no-ff", "side")
            commit({held: both})
            git("checkout", "-q", "main")
            commit({"README.md": "x"})
            git("update-ref", "refs/remotes/origin/main", "main")
            git("checkout", "-q", "fix/tested")
            def land(force=""):
                script = "\n".join((f"main={tmp} dir={tmp} usage_branch=fix/tested usage_force={force}", "targets=(artemis:media/own)", 'git_main() { git -C "$main" "$@"; }',
                                    'mise() { printf "%s\\n" "$*" >&2; [[ "$3" != fatal ]]; }', LandVanishedTests.FLATE, MOVED))
                return subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env, capture_output=True, text=True, timeout=30)

            for force in ("", "true"):
                result = land(force)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("artemis:Database/ns/b\n", result.stdout)

            commit({"notes.md": "branch"})
            git("checkout", "-q", "main")
            commit({"notes.md": "main"})
            git("update-ref", "refs/remotes/origin/main", "main")
            git("checkout", "-q", "fix/tested")
            result = land()
            self.assertEqual(result.returncode, 1)
            self.assertIn("Rebase failed", result.stderr)
            git("symbolic-ref", "HEAD")

    def test_stops_when_main_moved_a_file_out_of_what_was_tested(self):
        result = self.land("artemis:media/own", "kube/apps/media/other/artemis/a.yaml",
                           moved_from="kube/apps/media/own/artemis/a.yaml")
        self.assertEqual(result.returncode, 1)
        self.assertIn("main moved under your test", result.stderr)

    def test_stops_when_main_changed_the_old_folder_of_a_moved_app(self):
        apps = "kube/apps"
        for moved, stops in ((f"{apps}/old-media/old/artemis/a.yaml", True),
                             # The branch edits this file too, but does not move it.
                             (f"{apps}/media/other/base/a.yaml", False)):
            with self.subTest(moved=moved):
                result = self.land("artemis:media/old", moved,
                                   branch_moves=(f"{apps}/old-media/old", f"{apps}/media/old"))
                self.assertEqual("main moved under your test" in result.stderr, stops, result.stderr)
                self.assertEqual(result.returncode, 1 if stops else 0, result.stderr)

    def test_force_lands_anyway_and_an_unknown_target_stops(self):
        moved = "kube/clusters/artemis/apps/media/kustomization.yaml"
        self.assertEqual(self.land("artemis:flux-system/flux-system", moved, force="true").returncode, 0)
        result = self.land("artemis:media/missing", moved)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Cannot find the path of the Kustomization", result.stderr)


class RootListTests(unittest.TestCase):
    def test_every_namespace_reaches_flux(self):
        root = Path(__file__).resolve().parent.parent
        apps, flux = "frostlink/apps/kustomization.yaml", "artemis/flux/kustomization.yaml"
        with tempfile.TemporaryDirectory() as tmp:
            kube = Path(tmp, "kube/clusters")
            shutil.copytree(root / "kube/apps/flux-system", Path(tmp, "kube/apps/flux-system"))
            shutil.copytree(root / "kube/clusters", kube, ignore=shutil.ignore_patterns("kubeconfig", "talosconfig", "talos", "bootstrap", ".*"))
            Path(tmp, ".gitignore").write_text(".DS_Store\n")
            subprocess.run(["git", "init", "-q", tmp], check=True)
            for path, old, new, message in (
                (apps, "", "", ""),
                ("artemis/apps/.DS_Store", None, "x", ""),
                (apps, "  - ./matrix\n", "", "kustomization.yaml must hold exactly"),
                (apps, "  - ./matrix\n", "  - ./matrix\n  - ./matrix\n", "kustomization.yaml must hold exactly"),
                (apps, "  - ./matrix\n", "---\n  - ./matrix\n", "kustomization.yaml must hold exactly"),
                (apps, "resources:\n", "namespace: default\nresources:\n", "kustomization.yaml must hold exactly"),
                (apps, None, "", "kustomization.yaml must hold exactly"),
                (apps, "  - ../../../components/cluster-vars\n", "", "kustomization.yaml must hold exactly"),
                (apps, "  - ../../../components/flux-defaults\n", "", "kustomization.yaml must hold exactly"),
                ("frostlink/apps/new/kustomization.yaml", None, "kind: Kustomization\n", "frostlink/apps/kustomization.yaml must hold exactly"),
                (flux, "  - ./ks.yaml\n", "", "kustomization.yaml must hold exactly"),
                (flux, "  - ./ks.yaml\n", "  - ./ks.yaml\n  - ../apps\n", "kustomization.yaml must hold exactly"),
                (flux, "resources:\n", "namespace: default\nresources:\n", "kustomization.yaml must hold exactly"),
                ("../apps/flux-system/flux-instance/artemis/values.yaml", "artemis/flux", "frostlink/flux", "sync.path must be"),
                ("../apps/flux-system/flux-instance/frostlink/values.yaml", "frostlink/flux", "frostlink/apps", "sync.path must be"),
                ("../apps/flux-system/flux-instance/artemis/values.yaml", '"kube/clusters/artemis/flux"', "kube/clusters/artemis/flux", ""),
                ("../apps/flux-system/flux-instance/artemis/values.yaml", '    path: "kube', '    path: kube/clusters/artemis/apps\n  other:\n    path: "kube', "sync.path must be"),
                ("artemis/apps/loose.yaml", None, "kind: ConfigMap\n", "loose.yaml: nothing lists this"),
                ("artemis/flux/loose.yaml", None, "kind: ConfigMap\n", "loose.yaml: nothing lists this"),
            ):
                with self.subTest(path=path, new=new):
                    file = kube / path
                    before = file.read_text() if file.exists() else None
                    if old:
                        self.assertEqual(before.count(old), 1)
                    file.parent.mkdir(exist_ok=True)
                    file.write_text(new if old is None else before.replace(old, new) if old else before)
                    subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
                    result = subprocess.run(["bash", root / "scripts/check-root-lists.sh"], cwd=tmp, capture_output=True, text=True, timeout=60)
                    self.assertIn(message, result.stdout, result.stderr)
                    self.assertEqual(result.returncode, 1 if message else 0, result.stdout + result.stderr)
                    tree = subprocess.run(["git", "write-tree"], cwd=tmp, check=True, capture_output=True, text=True).stdout.strip()
                    subprocess.run(["git", "read-tree", "--empty"], cwd=tmp, check=True)
                    shipped = subprocess.run(["bash", root / "scripts/check-root-lists.sh", tree], cwd=tmp, capture_output=True, text=True, timeout=60)
                    self.assertEqual((shipped.returncode, shipped.stdout), (result.returncode, result.stdout), shipped.stderr)
                    if before is None:
                        file.unlink()
                    else:
                        file.write_text(before)


class LandVanishedTests(unittest.TestCase):
    CHECK = LAND[LAND.index("# Flux or Helm deletes an object"):LAND.index('\nif [[ -n "${usage_pr:-}" ]]; then\n    fjo pr merge')]

    APP = "kube/clusters/artemis/apps/ns/b.yaml"
    FLATE = 'flate() { kustomize build --load-restrictor=LoadRestrictionsNone "${@: -1}/apps"; }\n'

    KINDS = ("HelmRelease", "Alert", "Cluster", "ClusterRepository", "ClusterSecretStore", "CustomResourceDefinition", "Database", "DatabaseRole", "Dragonfly",
             "ExternalSecret", "Gateway", "Namespace", "ObjectStore", "Password", "PersistentVolumeClaim", "ResourceSet", "ScheduledBackup", "SnapshotPolicy",
             "SnapshotSchedule", "ZitadelOIDCClient")

    def land(self, change, *removes, base="HEAD~1", flate=FLATE, files=None, main=None, pr=""):
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args):
                subprocess.run(["git", "-C", tmp, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)
            files = files or {"kube/clusters/artemis/apps/kustomization.yaml": "resources: [ns]\n",
                     "kube/clusters/artemis/apps/ns/kustomization.yaml": "namespace: ns\nresources: [b.yaml, ../../../../apps/ns/a/ks.yaml, ../../../../apps/ns/b/ks.yaml]\n",
                     self.APP: self.objects(*self.KINDS, "Service"),
                     "kube/clusters/frostlink/apps/kustomization.yaml": "namespace: ns\nresources: [../../../apps/ns/a/ks.yaml]\n",
                     **{f"kube/apps/ns/{app}/ks.yaml": f"apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata:\n  name: {app}\n" for app in "ab"}}
            git("init", "-q")
            for state in (files, change):
                for path, text in state.items():
                    Path(tmp, path).parent.mkdir(parents=True, exist_ok=True)
                    Path(tmp, path).write_text(text)
                git("add", "-A")
                git("commit", "-q", "--allow-empty", "-m", "x")
            if main:
                git("checkout", "-q", "-b", "side", "HEAD~1")
                for path, text in main.items():
                    Path(tmp, path).parent.mkdir(parents=True, exist_ok=True)
                    Path(tmp, path).write_text(text)
                git("add", "-A")
                git("commit", "-q", "-m", "main")
                git("checkout", "-q", "-")
                base = "side"
            script = flate + 'git_main() { git -C "$tree_dir" "$@"; }\nmise() { echo "$3 $4" >&2; [[ "$3" != fatal ]]; }\n' + self.CHECK
            result = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, timeout=30,
                                    env={**os.environ, "tree_dir": tmp, "seen": base, "usage_branch": "HEAD", "usage_pr": pr or ("7" if main else ""), "TMPDIR": tmp, "usage_remove": " ".join(removes)})
            self.assertEqual(list(Path(tmp).glob("tmp.*")), [], "land leaves its render folder behind")
            return result

    @staticmethod
    def objects(*kinds, name="b"):
        return "".join(f"---\napiVersion: example.com/v1\nkind: {kind}\nmetadata:\n  name: {name}\n"
                       + ("  labels:\n    kustomize.toolkit.fluxcd.io/name: base\n" if kind == "Alert" else "") for kind in kinds)

    def test_stops_when_an_object_goes_away_unnamed(self):
        kinds = self.KINDS
        for kind in kinds:
            with self.subTest(kind=kind):
                owner = "@-/base" if kind == "Alert" else ""
                change = {self.APP: self.objects("Service", *(k for k in kinds if k != kind))}
                result = self.land(change)
                self.assertEqual((result.returncode, result.stdout), (1, f"artemis:{kind}/ns/b{owner}\n"), result.stderr)
                self.assertEqual(self.land(change, f"artemis:{kind}/ns/b{owner}").returncode, 0)
        renamed = self.land({self.APP: self.objects("HelmRelease", name="c") + self.objects("Service", *kinds[1:])})
        self.assertEqual((renamed.returncode, renamed.stdout), (1, "artemis:HelmRelease/ns/b\n"))
        self.assertEqual(self.land({self.APP: self.objects(*kinds)}).returncode, 0)

    def test_stops_when_the_owner_changes(self):
        for tool in ("kustomize", "helm"):
            with self.subTest(tool=tool):
                def owned(name):
                    return {self.APP: f"apiVersion: v1\nkind: HelmRelease\nmetadata:\n  name: b\n  labels:\n    {tool}.toolkit.fluxcd.io/name: {name}\n    {tool}.toolkit.fluxcd.io/namespace: ns\n"}
                files = {"kube/clusters/artemis/apps/kustomization.yaml": "namespace: ns\nresources: [ns/b.yaml]\n", **owned("old")}
                result = self.land(owned("new"), files=files)
                self.assertEqual((result.returncode, result.stdout), (1, "artemis:HelmRelease/ns/b@ns/old\n"), result.stderr)
                self.assertEqual(self.land(owned("new"), "artemis:HelmRelease/ns/b@ns/old", files=files).returncode, 0)

    def test_stops_when_helm_would_install_a_release_again(self):
        def release(chart="oci://example.com/old", tag="1", more=""):
            return {self.APP: f"apiVersion: v1\nkind: HelmRelease\nmetadata:\n  name: b\nspec:\n  chart:\n    spec:\n      url: {chart}\n      ref: {{tag: '{tag}'}}\n{more}"}
        files = {"kube/clusters/artemis/apps/kustomization.yaml": "namespace: ns\nresources: [ns/b.yaml]\n", **release()}
        self.assertEqual(self.land(release(tag="2"), files=files).returncode, 0)
        self.assertEqual(self.land(release("oci://mirror.example.com/x/old"), files=files).returncode, 0)
        for change in (release("oci://example.com/new"), *(release(more=f"  {key}: x\n") for key in ("releaseName", "storageNamespace", "targetNamespace"))):
            with self.subTest(change=change):
                result = self.land(change, files=files)
                self.assertEqual((result.returncode, result.stdout), (1, "artemis:HelmRelease/ns/b#old\n"), result.stderr)
                self.assertEqual(self.land(change, "artemis:HelmRelease/ns/b#old", files=files).returncode, 0)

        named = {**files, **release(more="  releaseName: x\n")}
        self.assertEqual(self.land(release(more="  releaseName: y\n"), files=named).stdout, "artemis:HelmRelease/ns/b#old#releaseName=x\n")
        both = ("  releaseName: x\n", "  targetNamespace: y\n")
        self.assertEqual(self.land(release(more="".join(reversed(both))), files={**files, **release(more="".join(both))}, flate='flate() { cat "${@: -1}/apps/ns/b.yaml"; }\n').returncode, 0)
        old, new = ({self.APP: f"apiVersion: v1\nkind: HelmRelease\nmetadata:\n  name: b\nspec:\n  chart:\n    spec:\n      chart: {chart}\n"} for chart in ("old", "new"))
        self.assertEqual(self.land(new, files={**files, **old}).stdout, "artemis:HelmRelease/ns/b#old\n")

    def test_real_flate_shows_a_crd_that_goes_away(self):
        crd = "apiVersion: apiextensions.k8s.io/v1\nkind: CustomResourceDefinition\nmetadata:\n  name: {0}s.example.com\nspec:\n  group: example.com\n  names: {{kind: X, plural: {0}s}}\n  scope: Namespaced\n  versions: []\n"
        files = {"kube/clusters/artemis/apps/kustomization.yaml": "resources: [../../../apps/ns/a/ks.yaml]\n",
                 "kube/apps/ns/a/ks.yaml": "apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata:\n  name: a\n  namespace: ns\nspec:\n  interval: 1h\n  path: ./kube/apps/ns/a/base\n  prune: true\n  sourceRef:\n    kind: OCIRepository\n    name: flux-system\n    namespace: flux-system\n",
                 "kube/apps/ns/a/base/kustomization.yaml": "resources: [x.yaml, y.yaml]\n",
                 "kube/apps/ns/a/base/x.yaml": crd.format("x"), "kube/apps/ns/a/base/y.yaml": crd.format("y")}
        result = self.land({"kube/apps/ns/a/base/kustomization.yaml": "resources: [y.yaml]\n"}, files=files, flate="")
        self.assertEqual((result.returncode, result.stdout), (1, "artemis:CustomResourceDefinition/-/xs.example.com@ns/a\n"), result.stderr)

    def test_stops_when_flate_fails_or_stays_empty(self):
        for flate in ("flate() { return 1; }\n", "flate() { :; }\n", 'flate() { echo "kind: x"; return 1; }\n'):
            with self.subTest(flate=flate):
                result = self.land({}, flate=flate)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Could not list", result.stderr)

    def test_stops_when_a_kustomization_goes_away_unnamed(self):
        dropped = {"kube/clusters/artemis/apps/ns/kustomization.yaml": "namespace: ns\nresources: [b.yaml, ../../../../apps/ns/a/ks.yaml]\n"}
        renamed = {"kube/apps/ns/a/ks.yaml": "apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata:\n  name: new\n"}
        broken = {"kube/clusters/artemis/apps/kustomization.yaml": "resources: [gone]\n"}
        for change, removes, code, out in (
            ({}, (), 0, ""), (dropped, (), 1, "artemis:ns/b\n"), (dropped, ("frostlink:ns/b",), 1, "artemis:ns/b\n"), (dropped, ("artemis:ns/b",), 0, ""),
            (renamed, (), 1, "artemis:ns/a\nfrostlink:ns/a\n"), (renamed, ("artemis:ns/a",), 1, "frostlink:ns/a\n"),
            (renamed, ("artemis:ns/a", "frostlink:ns/a"), 0, ""), (broken, (), 1, "")):
            with self.subTest(change=change, removes=removes):
                result = self.land(change, *removes)
                self.assertEqual((result.returncode, result.stdout), (code, out), result.stderr)
        for pr, error in (("", "Could not list"), ("7", "does not merge")):
            result = self.land({}, base="gone", pr=pr)
            self.assertEqual(result.returncode, 1)
            self.assertIn(error, result.stderr)

    def test_compares_with_the_tree_that_lands(self):
        part, lists = "kube/components/x/kustomization.yaml", "kube/clusters/artemis/apps/kustomization.yaml"
        files = {lists: "namespace: ns\nresources: [b.yaml]\ncomponents: [../../../components/x]\n", "kube/clusters/artemis/apps/b.yaml": self.objects("Service"),
                 part: "kind: Component\nresources: [a.yaml]\n", "kube/components/x/a.yaml": self.objects("Service", name="a")}
        dropped = {lists: "namespace: ns\nresources: [b.yaml]\n"}
        self.assertEqual(self.land(dropped, files=files).returncode, 0)
        grown = {"kube/components/x/a.yaml": files["kube/components/x/a.yaml"] + self.objects("Database", name="new")}
        result = self.land(dropped, files=files, main=grown)
        self.assertEqual((result.returncode, result.stdout), (1, "artemis:Database/ns/new\n"), result.stderr)
        # An object that only main has is not a removal by the branch.
        self.assertEqual(self.land({"kube/clusters/artemis/apps/b.yaml": self.objects("Secret")}, files=files, main=grown).returncode, 0)
        clash = self.land({lists: "namespace: x\nresources: [b.yaml]\n"}, files=files, main={lists: "namespace: y\nresources: [b.yaml]\n"})
        self.assertEqual(clash.returncode, 1)
        self.assertIn("does not merge", clash.stderr)

    def test_stops_when_the_comparison_fails(self):
        self.assertEqual(self.land({}).returncode, 0)
        for tool in ("tar", "yq", "jq", "sort", "mktemp"):
            with self.subTest(tool=tool):
                result = self.land({}, flate=self.FLATE + tool + "() { return 2; }\n")
                self.assertEqual(result.returncode, 1)
                self.assertIn("Could not list", result.stderr)


class RenderInputTests(unittest.TestCase):
    def test_leaves_out_what_the_artifact_leaves_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, tools = Path(tmp, "repo"), Path(tmp, "bin")
            both = ("kube/apps/ns/a/ks.yaml", "kube/apps/ns/a/base/a.yaml", "kube/components/x/a.yaml")
            for cluster in ("artemis", "frostlink"):
                for path in (*both, f"kube/apps/ns/a/{cluster}/a.yaml", f"kube/clusters/{cluster}/apps/a.yaml", f"kube/clusters/{cluster}/flux/a.yaml", f"kube/clusters/{cluster}/talos/a.yaml"):
                    Path(repo, path).parent.mkdir(parents=True, exist_ok=True)
                    Path(repo, path).write_text("a: 1\n")
            tools.mkdir()
            Path(tools, "flate").write_text('#!/bin/sh\nwhile [ "$1" != --source-root ]; do shift; done\ncd "${2#*=}" && find kube -type f ! -name render-root.yaml\n')
            Path(tools, "flate").chmod(0o755)
            env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "PATH": f"{tools}:{os.environ['PATH']}"}
            subprocess.run(["git", "init", "-q", repo], check=True, env=env)
            for cluster in ("artemis", "frostlink"):
                result = subprocess.run(["bash", Path(__file__).resolve().parent / "render-flux-ks.sh", repo, cluster, "ns", "a"], capture_output=True, text=True, env=env, timeout=30)
                self.assertEqual(sorted(result.stdout.split()), sorted((*both, f"kube/apps/ns/a/{cluster}/a.yaml", f"kube/clusters/{cluster}/apps/a.yaml", f"kube/clusters/{cluster}/flux/a.yaml")), result.stderr)


class LandArtifactTests(unittest.TestCase):
    def test_waits_for_each_cluster_whose_artifact_changes(self):
        for path, waits in (
            ("kube/clusters/artemis/flux/kustomization.yaml", "artemis"),
            ("kube/clusters/frostlink/flux/kustomization.yaml", "frostlink"),
            ("kube/clusters/artemis/apps/media/a.yaml", "artemis"),
            ("kube/apps/media/own/artemis/a.yaml", "artemis"),
            ("kube/apps/media/own/frostlink/upgrades/a.yaml", "frostlink"),
            ("kube/apps/media/own/base/a.yaml", "artemis frostlink"),
            ("kube/apps/media/own/ks.yaml", "artemis frostlink"),
            ("kube/apps/media/namespace.yaml", "artemis frostlink"),
            ("kube/components/a.yaml", "artemis frostlink"),
            ("kube/clusters/artemis/talos/a.yaml", ""),
        ):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tmp:
                script = "\n".join((
                    "export GIT_AUTHOR_NAME=Me GIT_AUTHOR_EMAIL=me@example.com GIT_COMMITTER_NAME=Me GIT_COMMITTER_EMAIL=me@example.com",
                    "git init -q; git commit -q --allow-empty -m one; before=$(git rev-parse HEAD)",
                    f"mkdir -p {Path(path).parent}; echo a > {path}; git add .; git commit -q -m two; sha=$(git rev-parse HEAD)",
                    'git_main() { git "$@"; }; mise() { :; }; clusters="artemis frostlink"', ARTIFACT,
                    'for c in $clusters; do [[ "${unchanged[$c]:-}" == yes ]] || echo "$c"; done'))
                env = {"PATH": os.environ["PATH"], "HOME": tmp, "GIT_CONFIG_NOSYSTEM": "1"}
                result = subprocess.run(["bash", "-euo", "pipefail", "-c", script], cwd=tmp, env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.stdout.split(), waits.split(), result.stderr)
                self.assertEqual(result.returncode, 0, result.stderr)


class PublishedClustersTests(unittest.TestCase):
    def test_every_folder_that_flux_reads_starts_a_publish(self):
        paths = (MISE.parent / ".forgejo/workflows/oci-push.yaml").read_text().split("    paths:\n")[1].split("  workflow_dispatch")[0]
        shared = [f"kube/{d.name}" for d in (MISE.parent / "kube").iterdir() if d.is_dir() and d.name != "clusters"]
        own = [f"kube/clusters/*/{d}" for d in ("apps", "components", "flux") if any((MISE.parent / "kube/clusters").glob(f"*/{d}"))]
        for folder in (*shared, *own):
            self.assertIn(f"- {folder}/**\n", paths)

    def test_picks_the_clusters_that_changed(self):
        workflow = (MISE.parent / ".forgejo/workflows/oci-push.yaml").read_text()
        start = workflow.index("          set -euo pipefail\n")
        step = textwrap.dedent(workflow[start:workflow.index("\n\n", start)])
        both, artemis, frostlink, none = "artemis=true\nfrostlink=true\n", "artemis=true\nfrostlink=false\n", "artemis=false\nfrostlink=true\n", "artemis=false\nfrostlink=false\n"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp, "repo")
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "GIT_CONFIG_GLOBAL": "/dev/null"}

            def git(*args):
                return subprocess.run(["git", "-C", repo, *args], env=env, check=True, capture_output=True, text=True).stdout.strip()

            def commit(path, text):
                file = repo / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(text)
                git("add", path)
                git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "t")
                return git("rev-parse", "HEAD")

            repo.mkdir()
            git("init", "-q")
            git("config", "uploadpack.allowAnySHA1InWant", "true")
            check = "scripts/check-root-lists.sh"
            start = commit(check, "exit 0\n")
            only_artemis = commit("kube/clusters/artemis/apps/a", "1")
            only_frostlink = commit("kube/clusters/frostlink/flux/a", "1")
            shared = commit("kube/components/a", "1")
            docs = commit("README.md", "1")
            app = commit("kube/apps/n/a/frostlink/a", "1")
            app_base = commit("kube/apps/n/a/base/a", "1")
            broken = commit(check, "exit 1\n")
            repaired = commit(check, "exit 0\n")
            component = commit("kube/components/b", "1")
            for name, event, before, sha, code, want in (
                ("artemis", "push", start, only_artemis, 0, artemis),
                ("frostlink", "push", only_artemis, only_frostlink, 0, frostlink),
                ("two pushed commits", "push", start, only_frostlink, 0, both),
                ("shared", "push", only_frostlink, shared, 0, both),
                ("shared component", "push", repaired, component, 0, both),
                ("nothing that Flux reads", "push", shared, docs, 0, none),
                ("app folder of one cluster", "push", docs, app, 0, frostlink),
                ("base folder of an app", "push", app, app_base, 0, both),
                ("first push", "push", "0" * 40, docs, 0, both),
                ("manual run", "workflow_dispatch", "", docs, 0, both),
                ("unknown commit before", "push", "1" * 40, docs, 0, both),
                ("commit before was never published", "push", broken, repaired, 0, both),
                ("commit fails its own check", "push", docs, broken, 1, ""),
                ("commit cannot be fetched", "push", docs, "1" * 40, 1, ""),
            ):
                with self.subTest(name), tempfile.TemporaryDirectory() as work:
                    out = Path(work, "out")
                    out.touch()
                    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step], cwd=work, capture_output=True, text=True, timeout=60, env={
                        **env, "CLONE_URL": f"file://{repo}", "GIT_TOKEN": "x", "EVENT": event, "BEFORE": before, "SHA": sha, "FORGEJO_OUTPUT": str(out)})
                    self.assertEqual((result.returncode, out.read_text()), (code, want), result.stdout + result.stderr)

            with self.subTest("fetch hangs twice"), tempfile.TemporaryDirectory() as work:
                calls, out, fake = Path(work, "calls"), Path(work, "out"), Path(work, "bin/timeout")
                fake.parent.mkdir()
                fake.write_text('#!/usr/bin/env bash\necho "$1" >> "$CALLS"\n[ "$(wc -l < "$CALLS")" -gt 2 ] || exit 143\nshift\nexec "$@"\n')
                fake.chmod(0o755)
                result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step], cwd=work, capture_output=True, text=True, timeout=60, env={
                    **env, "PATH": f"{fake.parent}:{env['PATH']}", "CALLS": str(calls), "CLONE_URL": f"file://{repo}", "GIT_TOKEN": "x",
                    "EVENT": "workflow_dispatch", "BEFORE": "", "SHA": docs, "FORGEJO_OUTPUT": str(out)})
                self.assertEqual((result.returncode, out.read_text(), calls.read_text()), (0, both, "45\n" * 3), result.stdout + result.stderr)


class LayoutTests(unittest.TestCase):
    def check(self, *changes):
        """Run the layout check on a copy of kube/ after each (path, change). A change of None deletes the path."""
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(root / "kube", Path(tmp, "kube"), ignore=shutil.ignore_patterns("kubeconfig", "talosconfig", ".*"))
            Path(tmp, "scripts").mkdir()
            shutil.copy(root / "scripts/check-kube-menus.py", Path(tmp, "scripts"))
            for path, change in changes:
                file = Path(tmp, "kube", path)
                if change is None:
                    shutil.rmtree(file) if file.is_dir() else file.unlink()
                    continue
                file.parent.mkdir(parents=True, exist_ok=True)
                before = file.read_text() if file.exists() else ""
                if isinstance(change, tuple):
                    self.assertEqual(before.count(change[0]), 1, (path, change[0]))
                    file.write_text(before.replace(*change))
                else:
                    file.write_text(change)
            return subprocess.run([root / "hooks/python", Path(tmp, "scripts/check-kube-menus.py")],
                                  capture_output=True, text=True, timeout=60)

    def rejects(self, message, *changes):
        with self.subTest(message=message, paths=[path for path, _ in changes]):
            result = self.check(*changes)
            self.assertIn(message, result.stdout, result.stderr)
            self.assertEqual(result.returncode, 1)

    RELOADER, OPERATOR, CRD = "apps/kube-system/reloader", "apps/flux-system/flux-operator", "apps/security/crowdsec"
    LINK = "clusters/frostlink/flux"
    KSGATE = "kube-system/ksgate"

    def test_passes_on_the_repo(self):
        result = self.check()
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)

    def test_lists(self):
        ks, menu = "  - ../../../../apps/kube-system/reloader/ks.yaml\n", "clusters/frostlink/apps/kube-system/kustomization.yaml"
        self.rejects("reloader/frostlink: frostlink does not list this app", (menu, (ks, "")))
        self.rejects("reloader/ks.yaml: exists but no cluster lists it", (menu, (ks, "")), (menu.replace("frostlink", "artemis"), (ks, "")))
        self.rejects("lists it 2 times", (menu, (ks, ks + ks)))
        self.rejects("entry does not exist", (menu, (ks, ks.replace("reloader", "gone"))))
        self.rejects("commented-out entry", (menu, (ks, ks + "  # - ./x\n")))
        self.rejects("belongs to the list of another namespace", ("clusters/frostlink/apps/media/kustomization.yaml", ("resources:\n", "resources:\n" + ks)))
        self.rejects("namespace.yaml: exists but frostlink does not list it", ("apps/new/namespace.yaml", "kind: Namespace\n"))
        self.rejects("new: no namespace.yaml", ("apps/new/app/ks.yaml", "{}\n"))
        self.rejects("loose.yaml: exists but no cluster lists it", ("apps/kube-system/loose.yaml", "kind: ConfigMap\n"))
        self.rejects("holds lists only", ("clusters/frostlink/apps/kube-system/reloader/values.yaml", "a: 1\n"))
        self.rejects("kube/base: must not exist", ("base/kube-system/new/ks.yaml", "{}\n"))
        media, clients = "clusters/artemis/apps/media/kustomization.yaml", "  - ../../../../components/oidc/clients\n"
        for ref in ("../../components/oidc/clients", "../../../../components/gone", "../../../../components/oidc"):
            self.rejects(f"component {ref} is not a folder", (media, (clients, f"  - {ref}\n")))
        self.rejects("components: must not exist", ("clusters/frostlink/components/x/kustomization.yaml", "kind: Component\n"))

    def test_lists_only_list(self):
        menu = "clusters/frostlink/apps/kube-system/kustomization.yaml"
        self.rejects("lists the folder ../../../../apps/kube-system/reloader/base", (menu, ("resources:\n", "resources:\n  - ../../../../apps/kube-system/reloader/base\n")))
        self.rejects("a list holds no configMapGenerator", (menu, ("resources:\n", "configMapGenerator:\n  - name: a\n    literals: [b=c]\nresources:\n")))
        for key in ("secretGenerator", "images", "replacements", "namePrefix"):
            self.rejects(f"a list holds no {key}", (menu, ("resources:\n", f"{key}: []\nresources:\n")))
        self.rejects("reloader/base/helmrelease.yaml; list the ks.yaml of an app", (menu, ("resources:\n", "resources:\n  - ../../../../apps/kube-system/reloader/base/helmrelease.yaml\n")))
        for line, wrong in (("kind: OCIRepository", "kind: GitRepository"), ("name: flux-system", "name: other"), ("namespace: flux-system", "namespace: other")):
            source = "    kind: OCIRepository\n    name: flux-system\n    namespace: flux-system\n"
            self.rejects("sourceRef must be the OCIRepository flux-system", (f"{self.LINK}/ks.yaml", (source, source.replace(f"    {line}\n", f"    {wrong}\n"))))
        victoria, lists = "apps/observability/victoria/frostlink", "clusters/frostlink/apps/observability/kustomization.yaml"
        text = (Path(__file__).resolve().parents[1] / "kube" / victoria / "ks-patch-vm-single.yaml").read_text()
        for moved in ("frostlink/vm-single-patch.yaml", "frostlink/patches/ks-patch-vm-single.yaml", "base/ks-patch-vm-single.yaml"):
            self.rejects(f"victoria/{moved} must be", (f"{victoria}/../{moved}", text), (f"{victoria}/ks-patch-vm-single.yaml", None), (lists, ("frostlink/ks-patch-vm-single.yaml", moved)))
        self.rejects("a patch targets vm-single, so it belongs in the frostlink/ folder of that app", ("apps/observability/fluent-bit/frostlink/ks-patch-vm-single.yaml", text),
                     (f"{victoria}/ks-patch-vm-single.yaml", None), (lists, ("victoria/frostlink/ks-patch-vm-single.yaml", "fluent-bit/frostlink/ks-patch-vm-single.yaml")))
        target = "    target:\n      group: kustomize.toolkit.fluxcd.io\n      kind: Kustomization\n      name: vm-single\n"
        self.rejects("needs target.name", (lists, (target, "")))
        self.rejects("needs target.name", (lists, (target, target.replace("      name: vm-single\n", ""))))
        self.rejects("write the patch ./a.yaml inline", ("components/cluster-vars/a.yaml", "kind: Kustomization\n"), ("components/cluster-vars/kustomization.yaml", ("patches:\n", "patches:\n  - path: ./a.yaml\n")))
        self.rejects("lists the folder ./b;", ("clusters/frostlink/apps/kustomization.yaml", ("resources:\n", "resources:\n  - ./apps\n")),
                     ("clusters/frostlink/apps/apps/kustomization.yaml", "resources: [./b]\n"), ("clusters/frostlink/apps/apps/b/kustomization.yaml", "resources: []\n"))
        self.rejects("lists the folder ../flux;", ("clusters/frostlink/apps/kustomization.yaml", ("resources:\n", "resources:\n  - ../flux\n")))
        self.rejects("lists the folder ./sub;", (menu, ("resources:\n", "resources:\n  - ./sub\n")), ("clusters/frostlink/apps/kube-system/sub/kustomization.yaml", "resources: []\n"))
        for folder in ("../media", "../../../artemis/apps/media"):
            self.rejects(f"lists the folder {folder};", (menu, ("resources:\n", f"resources:\n  - {folder}\n")))
        self.rejects("bootstrap/a.yaml; list the ks.yaml", ("clusters/frostlink/bootstrap/a.yaml", "kind: ConfigMap\n"), (f"{self.LINK}/kustomization.yaml", ("resources:\n", "resources:\n  - ../bootstrap/a.yaml\n")))
        self.rejects("alertmanager/alert.yaml; list the ks.yaml", (menu, ("resources:\n", "resources:\n  - ../../../../components/alerts/alertmanager/alert.yaml\n")))
        self.rejects("bootstrap/a.yaml; list the ks.yaml", ("clusters/frostlink/bootstrap/a.yaml", "kind: ConfigMap\n"), (menu, ("resources:\n", "resources:\n  - ../../bootstrap/a.yaml\n")))
        self.rejects("lists ./a.yaml; list the ks.yaml", ("clusters/frostlink/apps/kube-system/a.yaml", "kind: ConfigMap\n"), (menu, ("resources:\n", "resources:\n  - ./a.yaml\n")))

    def test_patched_depends_on(self):
        apoci = "apps/fediverse/apoci/frostlink/ks-patch.yaml"
        before = (Path(__file__).resolve().parents[1] / "kube" / apoci).read_text()
        self.rejects("patch a whole dependsOn entry, not /spec/dependsOn/0/name", (apoci, before + "- op: replace\n  path: /spec/dependsOn/0/name\n  value: gone\n"))
        self.rejects("dependsOn fediverse/gone, which frostlink does not run", (apoci, before + "- op: add\n  path: /spec/dependsOn/-\n  value:\n    name: gone\n"))

        whole = self.check((apoci, before + "- op: add\n  path: /spec/dependsOn/0\n  value:\n    name: vm-single\n    namespace: observability\n"))
        self.assertEqual((whole.returncode, whole.stdout), (0, ""), whole.stderr)

    def test_local_generator_option_wins(self):
        kust, config = "apps/fediverse/apoci/base/kustomization.yaml", "apps/fediverse/apoci/base/resources/config.yaml"
        root = Path(__file__).resolve().parents[1] / "kube"
        opt = "kustomize.toolkit.fluxcd.io/substitute: "
        self.rejects("nothing sets ${GONE}", (config, (root / config).read_text() + "x: ${GONE}\n"), (kust, (root / kust).read_text().replace(opt + "disabled", opt + "enabled")
                     .replace("      - apoci.yaml=./resources/config.yaml\n", "      - apoci.yaml=./resources/config.yaml\n    options:\n      annotations:\n        " + opt + "enabled\n")
                     .replace("generatorOptions:\n", "generatorOptions:\n  annotations:\n    " + opt + "disabled\n")))
        merged = self.check((config, (root / config).read_text() + "x: ${GONE}\n"), (kust, (root / kust).read_text()
                            .replace("      - apoci.yaml=./resources/config.yaml\n", "      - apoci.yaml=./resources/config.yaml\n    options:\n      annotations:\n        other: x\n")
                            .replace("generatorOptions:\n", "generatorOptions:\n  annotations:\n    " + opt + "disabled\n")))
        self.assertEqual((merged.returncode, merged.stdout), (0, ""), merged.stderr)

    def test_cluster_folders(self):
        self.rejects("frostlink lists this app, but it has no frostlink/ folder", (f"{self.RELOADER}/frostlink", None))
        self.rejects("crowdsec/artemis: artemis does not list this app", (f"{self.CRD}/artemis/kustomization.yaml", "resources: []\n"))
        self.rejects("only ks.yaml, base/ and cluster folders are allowed", (f"{self.RELOADER}/app/kustomization.yaml", "resources: []\n"))
        self.rejects("no cluster folder, so no cluster runs it", ("apps/kube-system/new/base/kustomization.yaml", "resources: []\n"))
        self.rejects("reloader/frostlink: reads nothing from base/", (f"{self.RELOADER}/frostlink/kustomization.yaml", "resources: []\n"))
        self.rejects("frostlink/old: no cluster reads this folder", (f"{self.RELOADER}/frostlink/old/kustomization.yaml", "resources: []\n"))
        self.rejects("entry does not exist: ./gone.yaml", (f"{self.RELOADER}/base/kustomization.yaml", ("resources:\n", "resources:\n  - ./gone.yaml\n")))
        self.rejects("frostlink/old: no cluster reads this folder", (f"{self.RELOADER}/frostlink/old/kustomization.yaml", ""))
        self.rejects("base/helmrelease.yaml: no kustomization.yaml reads this file", (f"{self.RELOADER}/base/kustomization.yaml", ("  - ./helmrelease.yaml\n", "")))
        self.rejects("file does not exist: ./gone.yaml", (f"{self.RELOADER}/artemis/kustomization.yaml", ("resources:\n", "patches:\n  - path: ./gone.yaml\nresources:\n")))
        self.rejects("file does not exist: ./values.yaml", ("apps/flux-system/flux-instance/artemis/values.yaml", None))
        self.rejects("components/oidc is not a folder", ("apps/fediverse/apoci/ks.yaml", ("components/kopiur\n", "components/oidc\n")))
        self.rejects("has no kustomization.yaml", (f"{self.RELOADER}/frostlink/kustomization.yaml", None), (f"{self.RELOADER}/frostlink/a.yaml", "a: 1\n"))

    def test_kustomizations(self):
        part = f"{self.OPERATOR}/artemis/ks.yaml"
        self.rejects("flux-operator is already a Kustomization", (part, ("  name: flux-operator-oidc\n", "  name: flux-operator\n")))
        self.rejects("flux-instance is already a Kustomization", (part, ("  name: flux-operator-oidc\n", "  name: flux-instance\n")))
        self.rejects("reloader is already a Kustomization", ("apps/kube-system/multus/ks.yaml", ("&app multus\n", "&app reloader\n")))
        for path in ("flux-instance/artemis", "flux-operator/frostlink/app", "flux-operator/artemis/missing", "flux-operator/base/app"):
            self.rejects("is not a folder inside", (part, ("flux-operator/artemis/oidc\n", path + "\n")))
        self.rejects("is not a folder inside", (part, ("  path: ./kube/apps/flux-system/flux-operator/artemis/oidc\n", "")))
        for path in (f"{self.KSGATE}/${{CLUSTER}}", "kube-system/reloader/base", "kube-system/reloader/artemis"):
            self.rejects("is not a folder inside", (f"{self.RELOADER}/ks.yaml", ("kube-system/reloader/${CLUSTER}", path)))
        self.rejects("sourceRef must be the ExternalArtifact reloader", (f"{self.RELOADER}/ks.yaml", ("    name: reloader\n", "    name: ksgate\n")))
        self.rejects("sourceRef must be the ExternalArtifact reloader", (f"{self.RELOADER}/ks.yaml", (
            "    kind: ExternalArtifact\n    name: reloader\n", "    kind: OCIRepository\n    name: flux-system\n")))
        self.rejects("is not a folder in kube/components/", ("apps/fediverse/apoci/ks.yaml", ("components/kopiur\n", "components/gone\n")))
        self.rejects("lists the ks.yaml of another cluster", ("clusters/frostlink/apps/kube-system/kustomization.yaml", (
            "reloader/ks.yaml", "../flux-system/flux-operator/artemis/ks.yaml")))

    def test_reads(self):
        kust, other = "kustomization.yaml", "../../ksgate/base"
        for ref in (other, "../frostlink", "..", "x/../../../ksgate/base", "../../../../clusters"):
            self.rejects(f"reads {ref};", (f"{self.RELOADER}/artemis/{kust}", ("resources:\n", f"resources:\n  - {ref}\n")))
        self.rejects("reads ../artemis;", (f"{self.RELOADER}/base/{kust}", ("resources:\n", "resources:\n  - ../artemis\n")))
        self.rejects(f"reads {other};", (f"{self.RELOADER}/base/{kust}", ("resources:\n", f"components: [{other}, ./x]\nresources:\n")))
        self.rejects("reads ../../apps/", (f"components/alerts/{kust}", ("resources:\n", f"resources:\n  - ../../apps/{self.KSGATE}/base\n")))
        for name in ("kustomization.yml", "Kustomization"):
            self.rejects("name it kustomization.yaml", (f"{self.RELOADER}/base/{name}", "resources: []\n"))

    def test_link_and_patches(self):
        link, menu, component = f"{self.LINK}/ks.yaml", "clusters/frostlink/apps/observability/kustomization.yaml", "    - ../../../../../components/kopiur\n"
        victoria, apoci = "apps/observability/victoria/frostlink/ks-patch-vm-single.yaml", "apps/fediverse/apoci/frostlink/ks-patch.yaml"
        self.rejects("must exist with path", (link, ("  path: ./kube/clusters/frostlink/apps\n", "  path: ./kube\n")))
        for change in (("  name: base\n", "  name: apps\n"), ("  prune: true\n", "  prune: false\n"), ("  wait: false\n", "  wait: false\n  suspend: true\n")):
            self.rejects("must be the Kustomization base", (link, change))
        self.rejects("dependsOn fediverse/gone, which frostlink does not run", ("apps/flux-system/flux-instance/frostlink/ks-patch.yaml", ("name: apoci\n", "name: gone\n")))
        self.rejects("dependsOn cert-manager/cert-manager, which frostlink does not run", (
            "clusters/frostlink/apps/cert-manager/kustomization.yaml", ("  - ../../../../apps/cert-manager/cert-manager/ks.yaml\n", "")))
        keep = "    kustomize.toolkit.fluxcd.io/prune: disabled\n"
        for kind, path in (("PersistentVolumeClaim", "apps/towonel/towonel/frostlink/pvc.yaml"), ("Cluster", "apps/database/postgres/base/cluster/cluster.yaml"), ("Namespace", "apps/media/namespace.yaml")):
            self.rejects(f"{kind} ", (path, (keep, "")))
        self.rejects("nothing sets ${GONE}", ("apps/towonel/towonel/frostlink/pvc.yaml", (keep, keep + "    test: ${GONE}\n")))
        self.rejects("the app has prune: false", ("apps/kube-system/coredns/artemis/helmrelease.yaml", (keep, "")))
        release = "---\napiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata:\n  name: second\n"
        coredns = "apps/kube-system/coredns/artemis/helmrelease.yaml"
        self.rejects("HelmRelease second: the app has prune: false", (coredns, (Path(__file__).resolve().parents[1] / "kube" / coredns).read_text() + release))
        kust = "apps/kube-system/coredns/artemis/kustomization.yaml"
        self.rejects("HelmRelease second: the app has prune: false", ("apps/kube-system/coredns/artemis/other.yaml", release), (kust, ("resources:\n", "resources:\n  - ./other.yaml\n")))
        self.rejects("HelmRelease second: the app has prune: false", ("apps/kube-system/coredns/artemis/app/other.yaml", release),
                     ("apps/kube-system/coredns/artemis/app/kustomization.yaml", "resources: [./other.yaml]\n"), (kust, ("resources:\n", "resources:\n  - ./app\n")))
        text = (Path(__file__).resolve().parents[1] / "kube" / kust).read_text()
        opaque = self.check(("apps/kube-system/coredns/artemis/opaque.yaml", "a: !custom x\na: 2\n"), (kust, text + "configMapGenerator:\n  - name: opaque\n    files: [opaque.yaml]\n"))
        self.assertEqual((opaque.returncode, opaque.stdout), (0, ""), opaque.stderr)
        self.rejects("PersistentVolumeClaim ", ("apps/towonel/towonel/frostlink/pvc.yaml", 'kind: "PersistentVolumeClaim"\nmetadata:\n  name: a\n'))
        self.rejects("${KOPIUR_CLAM} has no default", ("components/kopiur/snapshotpolicy.yaml", ("${KOPIUR_CLAIM:=config}", "${KOPIUR_CLAM}")))
        # Each of these made a backup of a volume that does not exist, with every other check green.
        self.rejects("sets KOPIUR_CLAM, but no file", ("apps/cortex/cliproxyapi/ks.yaml", ("KOPIUR_CLAIM:", "KOPIUR_CLAM:")))
        self.rejects("sets KOPIUR_SCHEDULES, but no file", ("apps/fediverse/apoci/frostlink/ks-patch.yaml", ("KOPIUR_SCHEDULE\n", "KOPIUR_SCHEDULES\n")))
        self.rejects("sets KOPIUR_CAPACTY, but no file", ("apps/observability/victoria/frostlink/ks-patch-vm-single.yaml", ("KOPIUR_CAPACITY", "KOPIUR_CAPACTY")))
        self.rejects("sonarr: nothing sets ${APP}, which kube/components/kopiur/snapshotpolicy.yaml uses", ("apps/media/sonarr/ks.yaml", ("      APP: *app\n", "")))
        self.rejects("vm-single: nothing sets ${APP}", ("apps/observability/victoria/frostlink/ks-patch-vm-single.yaml", ("      APP: server-volume-victoria-metrics-server-0\n", "")))
        sonarr, apoci = "apps/media/sonarr/ks.yaml", "apps/fediverse/apoci/frostlink/ks-patch.yaml"
        self.rejects("sonarr: sets APP to nothing", (sonarr, ("      APP: *app\n", "      APP:\n")))
        self.rejects("sonarr: sets APP to nothing", (sonarr, ("      APP: *app\n", '      APP: ""\n')))
        self.rejects("base fills in ${APP}", (sonarr, ("      APP: *app\n", "      APP: ${APP}-x\n")))
        self.rejects("base fills in ${CLUSTER_DOMAN}", (sonarr, ("      APP: *app\n", "      APP: ${CLUSTER_DOMAN}\n")))
        self.rejects("base fills in ${GONE}", ("apps/observability/victoria/frostlink/ks-patch-vm-single.yaml", ("KOPIUR_CAPACITY: 10Gi", "KOPIUR_CAPACITY: ${GONE}")))
        self.rejects("nothing sets ${APP}", (apoci, before := (Path(__file__).resolve().parents[1] / "kube" / apoci).read_text() + "- op: remove\n  path: /spec/postBuild/substitute/APP\n"))
        config = "apps/fediverse/apoci/base/resources/config.yaml"
        self.rejects("nothing sets ${CLUSTER_DOMAN}, which kube/apps/fediverse/apoci/base/resources/config.yaml uses", (config, (Path(__file__).resolve().parents[1] / "kube" / config).read_text() + "x: ${CLUSTER_DOMAN}\n"))
        self.rejects("nothing sets ${name}", ("apps/towonel/towonel/frostlink/pvc.yaml", (keep, keep + "    test: ${name}\n")))
        for text in ("${GONE:=x}", "${GONE:-x}", "$${GONE}", "${GONE}\n    kustomize.toolkit.fluxcd.io/substitute: disabled"):
            result = self.check(("apps/towonel/towonel/frostlink/pvc.yaml", (keep, keep + f"    test: {text}\n")))
            self.assertEqual((result.returncode, result.stdout), (0, ""), text)
        self.rejects("a patch adds the path ../../ksgate", (victoria, (component, "    - ../../ksgate\n")))
        self.rejects("a patch adds the path ../../../../../components/gone", (victoria, (component, component.replace("kopiur", "gone"))))
        self.rejects("a patch adds the path ./kube/apps", (apoci, ("value: H */6 * * *", f"value: ./kube/apps/{self.KSGATE}/base")))
        self.rejects("replaces a whole postBuild", (apoci, ("path: /spec/postBuild/substitute/KOPIUR_SCHEDULE", "path: /spec/postBuild")))
        self.rejects("a patch targets gone, which frostlink lists 0 times", (menu, ("      name: vm-agent\n", "      name: gone\n")))
        self.rejects("patch does not exist", (victoria, None))
        self.rejects("no patch with the target", ("components/cluster-vars/kustomization.yaml", ("cluster-vars!=disabled", "other!=disabled")))
        self.rejects("postBuild must be only substituteFrom", (link, ("        name: cluster-vars\n", "        name: other\n")))
        self.rejects("with CLUSTER: frostlink", (f"{self.LINK}/cluster-vars.yaml", ("CLUSTER: frostlink", "CLUSTER: artemis")))
        self.rejects("hands on", (f"{self.LINK}/cluster-vars.yaml", ("  CLUSTER: frostlink\n", "  CLUSTER: frostlink\n  EXTRA: a\n")))


# Stand in for Forgejo. It squashes in its own repo, so the main checkout sees nothing until it fetches.
PR_STUBS = r"""
export main root scenario
git_main() {
    [[ "$scenario $1" != "log_fails log" ]] || return 1
    git -C "$main" "$@"
}
server() { git -C "$root/origin" "$@"; }
kc() {
    [[ "$*" == "artemis get kustomization -n media $6 --ignore-not-found --request-timeout=5s -o jsonpath={.metadata.name}/{.spec.suspend}" ]] || return 99
    case "$scenario:$6" in
        unreadable:*) return 1 ;;
        running:own|second_running:second) printf '%s/' "$6" ;;
        new_app:*) ;;
        *:own|*:second) printf '%s/true' "$6" ;;
        *:typo) ;;
        *) return 99 ;;
    esac
}
push_main() {
    git -C "$root/other" pull -q
    mkdir -p "$root/other/$(dirname "$1")"
    echo "raced: true" > "$root/other/$1"
    git -C "$root/other" add "$1"
    git -C "$root/other" commit -q -m race
    git -C "$root/other" push -q origin main
}
fjo() {
    printf 'fjo %s\n' "$*" >> "$root/calls"
    case "$1 $2" in
        "api repos/Exikle/home-infra/pulls/7")
            if [[ ! -e "$root/merged" ]]; then
                [[ "$scenario" != api_empty ]] || return 0
                cat "$root/pr.json"
                return
            fi
            case "$scenario" in
                after_api_down) return 1 ;;
                after_api_empty) return 0 ;;
                after_api_unmerged) printf '{"merged": false, "merge_commit_sha": "%s"}' "$(cat "$root/merged")" ;;
                *) printf '{"merged": true, "merge_commit_sha": "%s"}' "$(cat "$root/merged")" ;;
            esac ;;
        "api repos/Exikle/home-infra/pulls?state=open&limit=50")
            [[ "$*" == *" --paginate --slurp" ]] || return 99
            case "$scenario" in
                list_down) return 1 ;;
                list_empty) return 0 ;;
                child_pr) printf '[[{"head": {"ref": "feat/other"}, "base": {"ref": "main"}}], [{"head": {"ref": "feat/child"}, "base": {"ref": "feat/tested"}}]]' ;;
                twin_pr) printf '[[{"head": {"ref": "feat/tested"}, "base": {"ref": "release"}}]]' ;;
                *) printf '[[{"head": {"ref": "feat/other"}, "base": {"ref": "main"}}]]' ;;
            esac ;;
        "pr checks")
            [[ -z "$race_checks" ]] || push_main "$race_checks"
            return "$checks" ;;
        "pr merge")
            [[ "$scenario" != refused ]] || return 1
            [[ -z "$race_merge" ]] || push_main "$race_merge"
            local squash
            squash="$(server commit-tree -p main -m "feat: squashed (#7)" "$(server merge-tree --write-tree main feat/tested)")"
            [[ "$scenario" == lost ]] || server update-ref refs/heads/main "$squash"
            printf '%s' "$squash" > "$root/merged"
            [[ -z "$race_after" ]] || push_main "$race_after"
            [[ "$scenario" != diverged ]] || git -C "$main" commit -q --allow-empty -m local ;;
        *) return 99 ;;
    esac
}
mise() {
    case "$*" in
        "run //:log "*) printf '%s\n' "$*" >&2; [[ "$3" != fatal ]] ;;
        "exec -- hk util check-conventional-commit "*) grep -qE '^(feat|fix)[(:]|^fixup!|^Merge branch' "$6" ;;
        "exec -- gitleaks git --redact --no-banner --ignore-gitleaks-allow --log-opts="*" .")
            local opts
            read -ra opts <<<"${8#--log-opts=}"
            printf 'gitleaks %s %s\n' "$PWD" "$(git log --format=%H "${opts[@]}" -s | paste -sd ' ')" >> "$root/calls"
            ! git log -p "${opts[@]}" | grep '^ *+.*SECRET' >/dev/null ;;
        "exec -- hk check --from-ref "*" --to-ref "*)
            printf 'hk %s %s\n' "$PWD" "$(git diff --name-only "$6" "$8" | paste -sd ' ')" >> "$root/calls"
            [[ "$scenario" != unformatted ]] ;;
        "run -q //:wt:dir feat/tested") (cd "$main" && usage_branch=feat/tested bash -euo pipefail -c "$WT_DIR") ;;
        "run //:wt:rm feat/tested"|"run //:wt:rm feat/tested --pr 7")
            (cd "$main" && usage_branch=feat/tested usage_pr="${5:-}" bash -euo pipefail -c "$WT_RM") ;;
        *) return 99 ;;
    esac
}
export -f mise fjo
"""


class PathTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    def test_globs_match_a_file(self):
        """A glob that matches nothing fails silently in hk, Renovate, Kritika and the labeler."""
        files = [".kritika.yaml", ".forgejo/labeler.yaml", "hk.pkl", ".k8s-schema-hook.yaml", *(p.relative_to(self.ROOT) for p in
                 [*self.ROOT.glob(".renovate/**/*.json5"), *self.ROOT.glob(".agents/instructions/*.md")])]
        for file in files:
            text = (self.ROOT / file).read_text()
            if str(file).endswith(".md"):
                text = text.split("---")[1] if text.startswith("---") else ""
            for glob in re.findall(r"""(?:- |["'])(kube/[^"'\s]*)""", text):
                with self.subTest(file=str(file), glob=glob):
                    options = re.search(r"{(.*?)}", glob)
                    each = [glob.replace(options[0], o) for o in options[1].split(",")] if options else [glob]
                    self.assertTrue(any(next(self.ROOT.glob(g), None) for g in each))

    def test_artifact_holds_only_its_own_cluster(self):
        workflow = (self.ROOT / ".forgejo/workflows/oci-push.yaml").read_text()
        rules = dict(zip(("artemis", "frostlink"), re.findall(r'ignore-paths: "(.*)"', workflow), strict=True))
        for cluster, other in (("artemis", "frostlink"), ("frostlink", "artemis")):
            shipped = ["kube/apps/a/b/ks.yaml", "kube/apps/a/b/base/x.yaml", f"kube/apps/a/b/{cluster}/x.yaml", "kube/apps/a/namespace.yaml",
                       "kube/components/a/x.yaml", f"kube/clusters/{cluster}/apps/a/x.yaml", f"kube/clusters/{cluster}/flux/x.yaml"]
            left_out = [f"kube/apps/a/b/{other}/x.yaml", f"kube/clusters/{other}/apps/a/x.yaml", f"kube/clusters/{cluster}/talos/x.yaml",
                        f"kube/clusters/{cluster}/bootstrap/x.yaml", f"kube/clusters/{cluster}/kubeconfig", "kube/clusters/tasks.toml", "AGENTS.md"]
            with self.subTest(cluster=cluster), tempfile.TemporaryDirectory() as tmp:
                subprocess.run(["git", "init", "-q", tmp], check=True)
                Path(tmp, ".gitignore").write_text(rules[cluster].replace(",", "\n") + "\n")
                found = subprocess.run(["git", "check-ignore", "--no-index", *shipped, *left_out], cwd=tmp, capture_output=True, text=True)
                self.assertEqual(found.stdout.split(), left_out, found.stderr)

    def test_bootstrap_reads_the_apps(self):
        for cluster in ("artemis", "frostlink"):
            for stage in ("00-crds", "01-apps"):
                with self.subTest(cluster=cluster, stage=stage), tempfile.TemporaryDirectory() as tmp:
                    result = subprocess.run(["helmfile", "-f", f"helmfile.d/{stage}.yaml", "write-values", "--output-file-template",
                                             tmp + "/{{ .Release.Namespace }}-{{ .Release.Name }}.yaml"],
                                            cwd=self.ROOT / "kube/clusters" / cluster / "bootstrap", capture_output=True, text=True, timeout=120)
                    self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            for file in (self.ROOT / "kube/clusters" / cluster / "bootstrap").rglob("*"):
                if file.suffix not in (".toml", ".yaml"):
                    continue
                for ref in re.findall(r"(?:\.\./)+apps/[\w./-]*", file.read_text()):
                    with self.subTest(file=str(file), ref=ref):
                        self.assertTrue((file.parent / ref).exists())

    def test_delete_ks_refuses_the_root_and_base(self):
        script = tomllib.loads((Path(__file__).resolve().parents[1] / "kube/clusters/tasks.toml").read_text())["delete-ks"]["run"]
        stub = 'mise() { [[ "$*" != *fatal* ]] || exit 3; }\nyq() { cat; }\nkubectl() { echo deleted; }\n'
        for ks, code, out in (("flux-system", 3, ""), ("base", 3, ""), ("flux-webhook", 0, "deleted\n")):
            with self.subTest(ks=ks):
                result = subprocess.run(["bash", "-euo", "pipefail", "-c", stub + script], capture_output=True, text=True, timeout=10,
                                        env={**os.environ, "usage_ns": "flux-system", "usage_ks": ks, "KUBE_CONTEXT": "none"})
                self.assertEqual((result.returncode, result.stdout), (code, out), result.stderr)

    def test_tasks_name_real_folders(self):
        for path in re.findall(r"\$MISE_MONOREPO_ROOT/(kube/[\w./-]+)", (self.ROOT / "kube/clusters/tasks.toml").read_text()):
            with self.subTest(path=path):
                self.assertTrue((self.ROOT / path).exists())

    def test_yaml_checks_find_a_problem(self):
        """A comment (the script finds the folders itself) and a list with namespace.yaml in the wrong place."""
        for script, text in (("check-yaml-comments.py", "---\n# A note.\nkind: ConfigMap\n"),
                             ("normalize-yaml-order.py", "---\napiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nresources:\n  - ../../a/ks.yaml\n  - ../../a/namespace.yaml\n")):
            for folder in ("kube/apps/a/b/base", "kube/clusters/artemis/apps/a"):
                with self.subTest(script=script, folder=folder), tempfile.TemporaryDirectory() as tmp:
                    Path(tmp, "scripts").mkdir()
                    shutil.copy(self.ROOT / "scripts" / script, Path(tmp, "scripts"))
                    file = Path(tmp, folder, "kustomization.yaml")
                    file.parent.mkdir(parents=True)
                    file.write_text(text)
                    check = ["--check", "kube"] if script.startswith("normalize") else []
                    result = subprocess.run([self.ROOT / "hooks/python", f"scripts/{script}", *check], cwd=tmp, capture_output=True, text=True, timeout=60)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn(f"{folder}/kustomization.yaml", result.stdout + result.stderr)


class LandPullRequestTests(unittest.TestCase):
    OWN = "kube/apps/media/own"
    MOVED_AWAY = "kube/apps/other/old/base/a.yaml"

    def land(self, *, pr_number="7", checks=0, scenario="", moved="README.md", dirty=False, force="", late="",
             target="media/own", race_checks="", race_merge="", race_after="", head_ref="feat/tested",
             head_sha="", repo_id=3, ahead=False, branch_moves=False, secret_in="", git_config=(), **changes):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        main, tree = root / "main", root / "tree"
        env = {"PATH": os.environ["PATH"], "HOME": str(root), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_AUTHOR_NAME": "Me", "GIT_AUTHOR_EMAIL": "me@example.com",
               "GIT_COMMITTER_NAME": "Me", "GIT_COMMITTER_EMAIL": "me@example.com",
               "WT_DIR": TASKS["wt:dir"]["run"], "WT_RM": TASKS["wt:rm"]["run"]}

        def git(*args, cwd=main):
            return subprocess.run(("git", *args), cwd=cwd, env=env, check=True, capture_output=True,
                                  text=True, timeout=10).stdout.strip()

        def commit(cwd, path, text):
            Path(cwd, path).parent.mkdir(parents=True, exist_ok=True)
            Path(cwd, path).write_text(text)
            git("add", path, cwd=cwd)
            git("commit", "-q", "-m", "change", cwd=cwd)

        git("init", "-q", "--bare", "-b", "main", str(root / "origin"), cwd=root)
        git("clone", "-q", str(root / "origin"), str(main), cwd=root)
        git("checkout", "-q", "-B", "main")
        commit(main, f"{self.OWN}/ks.yaml",
               f"kind: Kustomization\nmetadata:\n  name: own\nspec:\n  path: ./{self.OWN}/app\n"
               f"---\nkind: Kustomization\nmetadata:\n  name: second\nspec:\n  path: ./{self.OWN}/second\n")
        commit(main, ".gitattributes", "*.lock binary\n")
        commit(main, self.MOVED_AWAY, "old: 1\n")
        git("push", "-q", "-u", "origin", "main")
        git("clone", "-q", str(root / "origin"), str(root / "other"), cwd=root)
        git("worktree", "add", "-q", "-b", "feat/tested", str(tree))
        commit(tree, f"{self.OWN}/app/a.yaml", "a: 1\n")
        commit(tree, f"{self.OWN}/app/b.yaml", "b: 1\n")
        if branch_moves:
            git("mv", self.MOVED_AWAY, f"{self.OWN}/app/moved.yaml", cwd=tree)
            git("commit", "-q", "-m", "move", cwd=tree)
        git("push", "-q", "origin", "feat/tested", "feat/tested:refs/pull/7/head")
        head = git("rev-parse", "feat/tested")
        if moved:
            commit(root / "other", moved, "moved: true\n")
            git("push", "-q", "origin", "main", cwd=root / "other")
        if secret_in:
            git("fetch", "-q", "origin")
            if secret_in == "merge":
                git("merge", "-q", "--no-commit", "origin/main", cwd=tree)
            commit(tree, f"{self.OWN}/app/b.{'lock' if secret_in == 'lock' else 'yaml'}", "b: SECRET\n")
            if secret_in == "octopus":
                side = git("commit-tree", "-p", "origin/main", "-m", "side", "origin/main^{tree}")
                merge = git("commit-tree", "-p", "feat/tested~1", "-p", "origin/main", "-p", side, "-m", "merge",
                            "feat/tested^{tree}")
                git("reset", "-q", "--hard", merge, cwd=tree)
            git("push", "-q", "origin", "feat/tested", "feat/tested:refs/pull/7/head")
            head = git("rev-parse", "feat/tested")
        if ahead:
            git("commit", "-q", "--allow-empty", "-m", "local")
        if git_config:
            git("config", *git_config)
        if dirty:
            Path(tree, "late.txt").write_text("late\n")
        pr = {"state": "open", "draft": False, "title": "feat(media): own", "body": "What and why", "merged": False,
              "base": {"ref": "main", "repo_id": 3}, "head": {"ref": head_ref, "sha": head_sha or head, "repo_id": repo_id},
              } | changes
        (root / "pr.json").write_text(json.dumps(pr))
        (root / "calls").touch()
        settings = {"main": main, "dir": tree, "root": root, "usage_branch": "feat/tested", "usage_force": force,
                    "checks": checks, "scenario": scenario, "race_checks": race_checks, "race_merge": race_merge,
                    "race_after": race_after}
        if pr_number is not None:
            settings["usage_pr"] = pr_number
        script = "\n".join((
            " ".join(f"{name}={shlex.quote(str(value))}" for name, value in settings.items()),
            f"targets=(artemis:{target})", PR_STUBS, PR_ARG,
            # The commits here are unsigned; LandSignatureTests covers the signature check.
            TO_MAIN.replace('unsigned="$(', 'unsigned="$(: || '),
            'printf "%s %s\\n" "$before" "$sha" > "$root/range"', late, CLEANUP))
        result = subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env,
                                capture_output=True, text=True, timeout=20)
        calls = (root / "calls").read_text().splitlines()
        return result, calls, git, head, root

    def merges(self, calls):
        return [call for call in calls if call.startswith("fjo pr merge")]

    def assert_kept(self, git, root):
        self.assertTrue((root / "tree").exists())
        self.assertNotEqual(git("branch", "--list", "feat/tested"), "")
        self.assertNotEqual(git("ls-remote", "--heads", "origin", "feat/tested"), "")

    def assert_landed(self, result, git, root):
        self.assertEqual(result.returncode, 0, result.stderr)
        before, sha = (root / "range").read_text().split()
        self.assertEqual(git("diff", "--name-only", before, sha).splitlines(),
                         [f"{self.OWN}/app/a.yaml", f"{self.OWN}/app/b.yaml"])
        git("merge-base", "--is-ancestor", sha, "origin/main")
        self.assertFalse((root / "tree").exists())
        self.assertEqual(git("branch", "--list", "feat/tested"), "")
        return sha

    def test_merges_the_tested_commit_and_cleans_up(self):
        for case in ({"moved": None}, {}, {"scenario": "new_app"}, {"race_checks": "docs/a.md"}, {"race_merge": "docs/a.md"},
                     {"race_after": "docs/a.md"}):
            with self.subTest(case=case):
                result, calls, git, head, root = self.land(**case)
                sha = self.assert_landed(result, git, root)
                self.assertEqual(sha, (root / "merged").read_text())
                self.assertIn(f"fjo pr checks 7 --required --match-head-commit {head} -R Exikle/home-infra", calls)
                self.assertEqual(self.merges(calls),
                                 [f"fjo pr merge 7 --squash --subject feat(media): own (#7) --match-head-commit {head} "
                                  "-R Exikle/home-infra"])
                self.assertIn(f"gitleaks {root}/main {head} {git('rev-parse', f'{head}~1')}", calls)
                self.assertIn(f"hk {root}/tree {self.OWN}/app/a.yaml {self.OWN}/app/b.yaml", calls)
                self.assertNotIn("Rebasing", result.stderr)
                self.assertEqual(git("ls-remote", "--heads", "origin", "feat/tested"), "")

    def test_passes_the_title_on_unchanged(self):
        title = """feat(media): "own" 'app' `id` $HOME \\n"""
        result, calls, git, _, root = self.land(title=title)
        self.assert_landed(result, git, root)
        self.assertIn(f"--subject {title} (#7) --match-head-commit", self.merges(calls)[0])

    def test_without_a_pr_pushes_the_commits(self):
        result, calls, git, _, root = self.land(pr_number=None)
        self.assert_landed(result, git, root)
        self.assertEqual(calls, [])
        self.assertIn("Rebasing onto origin/main", result.stderr)
        self.assertEqual(git("log", "--format=%s", "-3", "origin/main").splitlines(), ["change"] * 3)

    def test_refuses_before_the_merge(self):
        own, checks = f"{self.OWN}/app/c.yaml", "The required checks are not green"
        moved, checkout = "main moved under your test, re-test", "The main checkout does not match"
        title = "not a conventional commit subject"
        for case, message in (({"state": "closed", "force": "true"}, "not open"),
                              ({"draft": True, "force": "true"}, "a draft"),
                              ({"base": {"ref": "other", "repo_id": 3}}, "does not target main"),
                              ({"repo_id": 4, "force": "true"}, "from a fork"), ({"repo_id": None}, "from a fork"),
                              ({"head_ref": "feat/other"}, "another branch"),
                              ({"head_sha": "0" * 40}, "not the local commit"),
                              ({"body": "⛔ Do not automerge: wait", "force": "true"}, "a hold note"),
                              ({"title": "fixup! nope"}, title), ({"title": "Merge branch 'x'"}, title),
                              ({"title": "own: the media app", "force": "true"}, title),
                              ({"scenario": "running", "force": "true"}, "The target is not suspended"),
                              ({"scenario": "second_running", "target": "media/own artemis:media/second"},
                               "The target is not suspended"),
                              ({"scenario": "unreadable", "force": "true"}, "Could not read the Kustomization"),
                              ({"secret_in": "commit", "force": "true"}, "The secret scan failed"),
                              ({"secret_in": "merge"}, "The secret scan failed"),
                              ({"secret_in": "lock"}, "The secret scan failed"),
                              ({"secret_in": "octopus", "force": "true"}, "more than two parents"),
                              ({"git_config": ("diff.orderFile", "/missing"), "force": "true"}, "git cannot read every change"),
                              ({"git_config": ("core.attributesFile", "/dev/null/x" + "/y" * 3000)}, "git cannot read every change"),
                              ({"scenario": "log_fails"}, "git cannot read every change"),
                              ({"scenario": "unformatted", "force": "true"}, "format and lint checks failed"),
                              ({"target": "media/typo", "moved": None}, "Cannot find the path"),
                              ({"checks": 1}, checks), ({"checks": 8}, checks),
                              ({"checks": 1, "force": "true"}, checks), ({"checks": 8, "force": "true"}, checks),
                              ({"moved": own}, moved), ({"race_checks": own}, moved),
                              ({"ahead": True, "moved": None}, checkout), ({"ahead": True, "force": "true"}, checkout),
                              ({"scenario": "api_empty"}, "Could not read the PR"),
                              ({"pr_number": ""}, "needs a PR number"), ({"pr_number": "7x"}, "needs a PR number")):
            with self.subTest(case=case):
                result, calls, git, _, root = self.land(**case)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.merges(calls), [])
                self.assertFalse((root / "range").exists())
                self.assert_kept(git, root)

    def test_stops_when_main_changed_a_file_the_branch_moved(self):
        old = self.MOVED_AWAY
        for case, message in (({"moved": old}, "main moved under your test, re-test"),
                              ({"race_checks": old}, "main moved under your test, re-test"),
                              ({"race_merge": old}, "main moved under your test just before")):
            with self.subTest(case=case):
                result, *_ = self.land(branch_moves=True, **case)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                result, _, git, _, root = self.land(**case)
                self.assert_landed(result, git, root)

    def test_force_skips_only_the_moved_main_stop(self):
        own = f"{self.OWN}/app/c.yaml"
        for case in ({"moved": own}, {"race_checks": own}, {"race_merge": own}):
            with self.subTest(case=case):
                result, _, git, _, root = self.land(force="true", **case)
                self.assert_landed(result, git, root)

    def test_stops_before_the_resume_when_the_merge_is_in_doubt(self):
        for case, message in (({"scenario": "refused"}, "The merge failed"),
                              ({"scenario": "lost"}, "The merge commit is not on main"),
                              ({"scenario": "after_api_down"}, "does not show the PR as merged"),
                              ({"scenario": "after_api_empty"}, "does not show the PR as merged"),
                              ({"scenario": "after_api_unmerged"}, "does not show the PR as merged"),
                              ({"scenario": "diverged"}, "the main checkout did not update"),
                              ({"race_merge": f"{self.OWN}/app/c.yaml"}, "main moved under your test just before")):
            with self.subTest(case=case):
                result, _, git, _, root = self.land(**case)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertFalse((root / "range").exists())
                self.assert_kept(git, root)

    def test_keeps_work_that_the_pr_did_not_merge(self):
        commit = 'git -C "$dir" commit -q --allow-empty -m late'
        for case in ({"dirty": True}, {"late": commit}, {"late": f'{commit}; git -C "$dir" push -q origin feat/tested'}):
            with self.subTest(case=case):
                result, _, git, _, root = self.land(**case)
                self.assertNotEqual(result.returncode, 0)
                self.assert_kept(git, root)

    def test_keeps_a_remote_branch_with_new_commits(self):
        late = ('git -C "$root/other" fetch -q; git -C "$root/other" checkout -q feat/tested; '
                'git -C "$root/other" commit -q --allow-empty -m late; git -C "$root/other" push -q origin feat/tested')
        result, _, git, _, root = self.land(late=late)
        self.assert_landed(result, git, root)
        self.assertIn("Kept the remote branch", result.stderr)
        self.assertNotEqual(git("ls-remote", "--heads", "origin", "feat/tested"), "")

    def test_keeps_a_remote_branch_that_another_open_pr_uses(self):
        for scenario in ("child_pr", "twin_pr", "list_down", "list_empty"):
            with self.subTest(scenario=scenario):
                result, _, git, _, root = self.land(scenario=scenario)
                self.assert_landed(result, git, root)
                self.assertIn("Kept the remote branch", result.stderr)
                self.assertNotEqual(git("ls-remote", "--heads", "origin", "feat/tested"), "")

    def test_warns_about_a_target_that_cannot_be_suspended(self):
        for scenario, warns in (("new_app", True), ("", False)):
            with self.subTest(scenario=scenario):
                result, *_ = self.land(scenario=scenario)
                self.assertEqual("Not in the cluster yet" in result.stderr, warns)

    def test_the_pr_flag_has_the_name_that_the_scripts_read(self):
        self.assertIn('#USAGE flag "--pr <number>"', LAND)
        self.assertIn('flag "--pr <number>"', TASKS["wt:rm"]["usage"])

    def test_removing_the_worktree_fetches_the_merge_first(self):
        late = 'fjo pr merge 7; cd "$main"; mise run //:wt:rm feat/tested --pr 7; exit'
        result, _, git, _, root = self.land(late=late, pr_number=None, moved=None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((root / "tree").exists())
        self.assertEqual(git("branch", "--list", "feat/tested"), "")

    def test_removing_the_worktree_needs_the_merged_pr(self):
        rm = 'cd "$main"; mise run //:wt:rm feat/tested'
        lost = 'server commit-tree -p main -m lost main^{tree} > "$root/merged"; '
        for case, message in (({"late": rm}, "add --pr"),
                              ({"late": f"{rm} --pr 7", "pr_number": None, "moved": None}, "The PR is not merged"),
                              ({"late": f"{lost}{rm} --pr 7"}, "its merge commit is not on main")):
            with self.subTest(case=case):
                result, _, git, _, root = self.land(**case)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assert_kept(git, root)


if __name__ == "__main__":
    unittest.main()
