#!/usr/bin/env python3
"""Test the moved-main check, the signature check and the post-push resume block offline with `python3 scripts/test-land.py`."""

from pathlib import Path
import os
import subprocess
import tempfile
import unittest


LAND = (Path(__file__).resolve().parents[1] / ".mise/tasks/land.sh").read_text()
KC = next(line for line in LAND.splitlines() if line.startswith("kc()"))
CARRIES = LAND[LAND.index("is_target() {"):LAND.index('\nclusters="$(')]
PRECHECK = LAND[LAND.index("# A paused parent"):LAND.index("\ngit_main fetch origin\n")]
MOVED = LAND[LAND.index('base="$(git_main merge-base'):LAND.index("\n# The rebase above")]
SIGNED = LAND[LAND.index("# The rebase above"):LAND.index('\nsha="$(git_main')]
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
                self.assertIn("Left frostlink:apps/demo-config suspended.", result.stderr)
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
                    "its artifact carries 0123456789abcdef0123456789abcdef01234567.",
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
        self.assertLess(LAND.index('git -C "$dir" rebase origin/main'), LAND.index(SIGNED))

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
        "kube/clusters/artemis/apps/media/own/ks.yaml": ("own", "./kube/clusters/artemis/apps/media/own/app"),
        "kube/clusters/artemis/apps/flux-system/base/ks.yaml": ("base", "./kube/base"),
        "kube/base/media/shared/ks.yaml": ("shared", "./kube/clusters/${CLUSTER}/apps/media/shared/app"),
    }

    def land(self, target, moved, *, force="", moved_from=None):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "GIT_CONFIG_NOSYSTEM": "1"}

            def run(*args):
                subprocess.run(args, cwd=tmp, env=env, check=True, capture_output=True, timeout=10)

            def commit(path, text):
                Path(tmp, path).parent.mkdir(parents=True, exist_ok=True)
                Path(tmp, path).write_text(text)
                run("git", "add", path)
                run("git", "-c", "user.name=Me", "-c", "user.email=me@example.com", "commit", "-q", "-m", "change")

            run("git", "init", "-q", "-b", "main")
            commit("kube/clusters/artemis/apps/media/own/app/a.yaml", "moved: true\n")
            for path, (name, spec_path) in self.KS.items():
                commit(path, f"kind: Kustomization\nmetadata:\n  name: {name}\nspec:\n  path: {spec_path}\n")
            run("git", "branch", "fix/tested")
            if moved_from:
                Path(tmp, moved_from).unlink()
                run("git", "add", moved_from)
            commit(moved, "moved: true\n# changed on main\n" if not moved_from else "moved: true\n")
            run("git", "update-ref", "refs/remotes/origin/main", "main")
            run("git", "checkout", "-q", "fix/tested")
            script = "\n".join((
                f"main={tmp} dir={tmp} usage_branch=fix/tested usage_force={force}", f"targets=({target})",
                'git_main() { git -C "$main" "$@"; }',
                'mise() { printf "%s\\n" "$*" >&2; [[ "$3" != fatal ]]; }', MOVED,
                'git -C "$dir" merge-base --is-ancestor origin/main HEAD'))
            return subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env,
                                  capture_output=True, text=True, timeout=10)

    def test_stops_only_when_main_changed_what_was_tested(self):
        root, shared, own = "flux-system/flux-system", "media/shared", "media/own"
        for target, moved, stops in (
            (f"artemis:{own}", "kube/clusters/artemis/apps/media/own/app/a.yaml", True),
            (f"artemis:{own}", "kube/clusters/artemis/apps/media/other/app/a.yaml", False),
            (f"artemis:{shared}", "kube/clusters/artemis/apps/media/shared/app/values.yaml", True),
            (f"artemis:{shared}", "kube/clusters/frostlink/apps/media/shared/app/values.yaml", False),
            (f"frostlink:{shared}", "kube/clusters/frostlink/apps/media/shared/app/values.yaml", True),
            (f"artemis:{root}", "kube/clusters/artemis/apps/media/kustomization.yaml", True),
            (f"artemis:{root}", "kube/clusters/frostlink/apps/media/kustomization.yaml", False),
            (f"artemis:{root}", "README.md", False),
            (f"artemis:{root}", "kube/clusters/artemis/talos/a.yaml", False),
            ("artemis:flux-system/base", "kube/clusters/artemis/apps/flux-system/base/cluster-vars.yaml", True),
            (f"artemis:{shared}", "kube/clusters/artemis/apps/flux-system/base/cluster-vars.yaml", True),
            (f"artemis:{shared}", "kube/clusters/frostlink/apps/flux-system/base/cluster-vars.yaml", False),
            (f"artemis:{own}", "kube/clusters/artemis/apps/media/own/app2/a.yaml", False),
            (f"artemis:{own}", "kube/clusters/artemis/apps/media/own/ks.yaml", True),
            (f"artemis:{own}", "kube/clusters/artemis/components/oidc/app/a.yaml", True),
            (f"artemis:{own}", "kube/clusters/frostlink/components/envoy/a.yaml", False),
            (f"artemis:{own}", "kube/base/media/other/app/a.yaml", True),
            (f"artemis:{own}", "kube/components/alerts/a.yaml", True),
            (f"artemis:{root}", "kube/clusters/artemis/components/oidc/clients/a.yaml", True),
            ("artemis:flux-system/base", "kube/clusters/artemis/apps/media/own/app/a.yaml", False),
            (f"artemis:{root} frostlink:{shared}", "kube/clusters/frostlink/apps/media/shared/app/values.yaml", True),
            (f"artemis:{own} frostlink:{shared}", "kube/clusters/artemis/apps/media/own/app/a.yaml", True),
        ):
            with self.subTest(target=target, moved=moved):
                result = self.land(target, moved)
                self.assertEqual(result.returncode, 1 if stops else 0, result.stderr)
                self.assertEqual("main moved under your test" in result.stderr, stops)
                self.assertEqual("Rebasing onto origin/main" in result.stderr, not stops)

    def test_stops_when_main_moved_a_file_out_of_what_was_tested(self):
        result = self.land("artemis:media/own", "kube/clusters/artemis/apps/media/other/a.yaml",
                           moved_from="kube/clusters/artemis/apps/media/own/app/a.yaml")
        self.assertEqual(result.returncode, 1)
        self.assertIn("main moved under your test", result.stderr)

    def test_force_lands_anyway_and_an_unknown_target_stops(self):
        moved = "kube/clusters/artemis/apps/media/kustomization.yaml"
        self.assertEqual(self.land("artemis:flux-system/flux-system", moved, force="true").returncode, 0)
        result = self.land("artemis:media/missing", moved)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Cannot find the path of the Kustomization", result.stderr)


if __name__ == "__main__":
    unittest.main()
