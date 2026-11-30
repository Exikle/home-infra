#!/usr/bin/env python3
"""Test the post-push resume block offline with `python3 scripts/test-land.py`."""

from pathlib import Path
import subprocess
import tomllib
import unittest


CONFIG = Path(__file__).resolve().parents[1] / ".mise/config.toml"
LAND = tomllib.loads(CONFIG.read_text())["tasks"]["land"]["run"]
KC = next(line for line in LAND.splitlines() if line.startswith("kc()"))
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
    targets+=("$cluster:apps/demo-config" "$cluster:apps/other")
done
sha=0123456789abcdef0123456789abcdef01234567

kubectl() {
    [[ "$1" == --context && " $clusters " == *" $2 "* && "$3" == get && "$5" == -n ]] || return 99
    printf 'get %s %s/%s %s\n' "$2" "$6" "$7" "$4" >&3
    case "$4:$7" in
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
                *) printf 'main@sha1:%s' "$sha" ;;
            esac
            ;;
        *) return 99 ;;
    esac
}

flux() {
    printf 'resume %s %s/%s\n' "$1" "$2" "$3" >&3
    [[ "$scenario:$3" != resume_failure:demo-config && "$scenario:$3" != root_failure:flux-system ]]
}

mise() {
    local cluster
    case "$1:$2" in
        run://:log) return 0 ;;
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
    def run_resume(self, scenario, clusters="artemis"):
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", "\n".join((STUBS, KC, RESUME)),
             "test-land", scenario, clusters],
            capture_output=True, text=True, timeout=10, env={},
        )

    def test_ready_resumes_root_then_targets_in_both_clusters(self):
        for cluster, source_ns in (("artemis", "apps"), ("frostlink", "artifacts")):
            with self.subTest(cluster=cluster):
                result = self.run_resume("ready", cluster)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), [
                    f"resume {cluster} flux-system/flux-system",
                    f"get {cluster} apps/demo-config kustomization",
                    f"get {cluster} {source_ns}/demo externalartifact",
                    f"resume {cluster} apps/demo-config",
                    f"get {cluster} apps/other kustomization",
                    f"resume {cluster} apps/other",
                ])

    def test_timeout_leaves_targets_suspended_and_prints_resume_command(self):
        for scenario in ("timeout", "artifact_read_failure"):
            with self.subTest(scenario=scenario):
                result = self.run_resume(scenario, "frostlink")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout.count("externalartifact"), 36)
                self.assertEqual(result.stdout.count("resume "), 1)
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
                self.assertEqual(result.stdout.count("resume "), 1)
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
                        "mise run //kube/clusters/frostlink:resume-ks flux-system flux-system",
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
        self.assertEqual(result.stdout.splitlines(), ["resume artemis flux-system/flux-system"])
        recovery = [line.strip() for line in result.stderr.splitlines()
                    if line.startswith("  mise run ")]
        self.assertEqual(recovery[:3], [
            "mise run //kube/clusters/artemis:resume-ks flux-system flux-system",
            "mise run //kube/clusters/frostlink:resume-ks flux-system flux-system",
            "mise run //kube/clusters/artemis:resume-ks apps demo-config",
        ])
        self.assertIn("Check whether it is still suspended", result.stderr)


if __name__ == "__main__":
    unittest.main()
