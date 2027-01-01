#!/usr/bin/env python3
"""Unit tests for check-frostlink-metrics.py."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check", Path(__file__).with_name("check-frostlink-metrics.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

BADGES = [{"id": "up", "query": "sum(up)"}]


def docs(expr, regex=("up", "kopiur_.+"), record=None):
    rule = {"record": record, "expr": expr} if record else {"alert": "A", "expr": expr}
    relabel = [{"action": "keep", "sourceLabels": ["__name__"], "regex": list(regex)}]
    return [
        {"kind": "VMAgent", "spec": {"remoteWrite": [{"inlineUrlRelabelConfig": relabel}, {}]}},
        {"kind": "VMRule", "metadata": {"name": "r"}, "spec": {"groups": [{"rules": [rule]}]}},
    ]


class Metrics(unittest.TestCase):
    def test_reads_only_metric_names(self):
        expr = '''sum by (pod, job) (rate(a_total{x="b{c", y=~"d|e"}[5m])) / on (pod) group_left (node) topk(1, b:rate)
          > 1e3 and c offset 5m unless ignoring (reason) absent(d) # comment_word'''
        self.assertEqual(mod.metrics(expr), {"a_total", "b:rate", "c", "d"})

    def test_function_with_space_and_numbers(self):
        self.assertEqual(mod.metrics("max_over_time (a[1h:5m]) * 0x1F + Inf"), {"a"})

    def test_keywords_in_their_place(self):
        expr = "a > bool b and c offset 5m or sum(d) by (x) limit 3 unless rate(e[5m]) keep_metric_names default NaN"
        self.assertEqual(mod.metrics(expr), {"a", "b", "c", "d", "e"})

    def test_keywords_as_metric_names(self):
        for name in ("bool", "start", "end", "limit", "offset", "default", "group_left"):
            self.assertEqual(mod.metrics(f"up + {name}"), {"up", name})
            self.assertEqual(mod.metrics(f"sum({name}) > 1"), {name})

    def test_names_that_start_like_a_join_modifier(self):
        for name in ("group_left:total", "group_right_total", "on:total", "by_total"):
            self.assertEqual(mod.metrics(f"up + on(job) {name}"), {"up", name})
        for name in ("group_left.total", "group_right.total", "on.total"):
            self.assertRaises(ValueError, mod.metrics, f"up + on(job) {name}")

    def test_quote_in_a_comment(self):
        self.assertEqual(mod.metrics("a # it's\n + b # isn't"), {"a", "b"})


class Check(unittest.TestCase):
    def test_kept(self):
        self.assertEqual(mod.check(docs("up == 0 or kopiur_x > 1"), BADGES), [])

    def test_rule_reads_dropped_metric(self):
        self.assertEqual(len(mod.check(docs("absent(other_metric)"), BADGES)), 1)

    def test_badge_reads_dropped_metric(self):
        self.assertEqual(len(mod.check(docs("up"), [{"id": "b", "query": "count(other)"}])), 1)

    def test_match_is_anchored(self):
        self.assertEqual(len(mod.check(docs("up_total"), BADGES)), 1)

    def test_name_selector_fails(self):
        self.assertEqual(len(mod.check(docs('{__name__=~"up|x"}'), BADGES)), 1)
        self.assertEqual(len(mod.check(docs('count({"other"})'), BADGES)), 1)
        self.assertEqual(len(mod.check(docs('count({a="b", "other"})'), BADGES)), 1)

    def test_selector_without_a_name_fails(self):
        for expr in ('absent({job="x"})', '{job="x"}', 'up or {job="x"}', 'up == 0 and  {job="x"} > 1'):
            self.assertEqual(len(mod.check(docs(expr), BADGES)), 1, expr)
        self.assertEqual(mod.check(docs('up {job="x"} or up{}'), BADGES), [])

    def test_unreadable_names_fail(self):
        for expr in ("up.total", "up.total{a='b'}", "sum(rate(up.total[5m]))", "up\\-total", "upé", "bool"):
            self.assertEqual(len(mod.check(docs(expr), BADGES)), 1, expr)
        self.assertEqual(mod.check(docs("up > 1.5 and up < .5 or up * 1e3 > 0.1"), BADGES), [])

    def test_other_relabel_rules_fail(self):
        for change in ({"if": '{job="x"}'}, {"action": "drop"}, {"sourceLabels": ["job"]}):
            changed = docs("up")
            changed[0]["spec"]["remoteWrite"][0]["inlineUrlRelabelConfig"][0].update(change)
            self.assertEqual(len(mod.check(changed, BADGES)), 1, change)

    def test_prometheus_rule_is_read(self):
        changed = docs("other")
        changed[1]["kind"] = "PrometheusRule"
        self.assertEqual(len(mod.check(changed, BADGES)), 1)

    def test_label_values_are_not_names(self):
        self.assertEqual(mod.check(docs('up{a = "", b!="x", c=~ "y|z", d !~"w"}'), BADGES), [])

    def test_recorded_metric_is_not_filtered(self):
        both = docs("up", record="job:up") + docs("job:up == 0 and ALERTS")[1:]
        self.assertEqual(mod.check(both, BADGES), [])

    def test_empty_render_fails(self):
        self.assertTrue(mod.check([], BADGES))
        self.assertTrue(mod.check(docs("up")[:1], BADGES))
        self.assertTrue(mod.check(docs("up"), None))


if __name__ == "__main__":
    unittest.main()
