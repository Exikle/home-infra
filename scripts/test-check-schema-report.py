#!/usr/bin/env python3
"""Unit tests for check-schema-report.py."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check", Path(__file__).with_name("check-schema-report.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

BOX = "/spec/template/spec/containers/0"


def run(*results):
    return mod.check({"report": {"results": list(results)}})


def result(status="valid", reason=None, *violations):
    return {
        "resource": {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "media", "name": "silo"},
        "idx": 1,
        "status": status,
        "reason": reason,
        "violations": [{"path": p, "message": m} for p, m in violations],
    }


def invalid(*violations):
    return run(result("invalid", "schema-violation", *violations))[0]


class Report(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(run(result())[:2], ([], []))

    def test_wrapper_line_is_dropped(self):
        faults = invalid((BOX, "validation failed"), (BOX + "/image", "got number, want string"))
        self.assertEqual(faults, [f"Deployment media/silo {BOX}/image: got number, want string"])

    def test_other_parent_line_is_kept(self):
        self.assertEqual(len(invalid((BOX, "missing property 'name'"), (BOX + "/image", "got number, want string"))), 2)

    def test_unknown_status_fails(self):
        self.assertEqual(len(run(result("error", "new-reason"))[0]), 1)

    def test_validation_failed_alone_fails(self):
        self.assertEqual(len(invalid((BOX, "validation failed"))), 1)

    def test_invalid_with_no_detail_fails(self):
        self.assertEqual(len(invalid()), 1)

    def test_parse_error_has_no_resource(self):
        broken = {"resource": None, "idx": 3, "status": "invalid", "reason": "yaml-parse-error", "violations": [{"message": "line 2"}]}
        self.assertEqual(run(broken)[0], ["document 3 line 2"])

    def test_outage_only_warns(self):
        errors, warnings, _ = run(result("invalid", "schema-load-error", ("", "GET failed")))
        self.assertEqual((errors, len(warnings)), ([], 1))
        lost = result("invalid", "schema-load-error", ("", "GET failed"))
        self.assertIn("2 objects not checked", run(lost, lost)[1][0])

    def test_unreadable_schema_fails(self):
        for why in ("parse schema: bad YAML", "compile schema: not valid"):
            errors, warnings, _ = run(result("invalid", "schema-load-error", ("", f"https://x/configmap_v1.json: {why}")))
            self.assertEqual((len(errors), warnings), (1, []), why)

    def test_missing_schema_is_listed(self):
        restore = result("skipped", "schema-not-found")
        restore["resource"] = {"apiVersion": "kopiur.home-operations.com/v1alpha1", "kind": "Restore", "name": "x"}
        errors, warnings, summary = run(restore, restore, result())
        self.assertEqual((errors, warnings), ([], []))
        self.assertEqual(summary, ["3 objects, 2 without a schema", "no schema: kopiur.home-operations.com/v1alpha1 Restore (2)"])

    def test_core_kind_without_a_schema_fails(self):
        for api, kind in (
            ("v1", "ConfigMap"),
            ("apps/v1", "Deployment"),
            ("batch/v1", "CronJob"),
            ("rbac.authorization.k8s.io/v1", "Role"),
            ("kustomize.toolkit.fluxcd.io/v1", "Kustomization"),
            ("gateway.networking.k8s.io/v1", "HTTPRoute"),
            ("helm.toolkit.fluxcd.io/v2", "HelmRelease"),
            ("fluxcd.controlplane.io/v1", "ResourceSet"),
        ):
            lost = result("skipped", "schema-not-found")
            lost["resource"] = {"apiVersion": api, "kind": kind, "name": "x"}
            self.assertEqual(len(run(lost)[0]), 1, kind)

    def test_every_bad_object_is_reported(self):
        bad = result("invalid", "schema-violation", (BOX, "bad"))
        self.assertEqual(len(run(bad, bad)[0]), 2)

    def test_empty_report_fails(self):
        self.assertEqual(len(run()[0]), 1)

    def test_any_bad_file_fails_the_run(self):
        reports = [result("invalid", "schema-violation", (BOX, "bad")), result("invalid", "schema-load-error")]
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp, str(i)) for i in range(2)]
            for path, r in zip(paths, reports):
                path.write_text(json.dumps({"report": {"results": [r]}}))
            script = [sys.executable, spec.origin]
            bad = subprocess.run([*script, *paths], capture_output=True, text=True)
            good = subprocess.run([*script, paths[1]], capture_output=True, text=True)
        self.assertEqual((bad.returncode, good.returncode), (1, 0))
        self.assertIn(f"::error::Deployment media/silo {BOX}: bad", bad.stdout)
        self.assertIn("::warning::1 objects not checked", good.stdout)
        self.assertIn("1 objects, 0 without a schema", good.stdout)


if __name__ == "__main__":
    unittest.main()
