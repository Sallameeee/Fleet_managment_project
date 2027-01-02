"""python3 -m unittest discover -s security/scripts -v"""

import contextlib
import datetime as dt
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import gate

TODAY = dt.date(2027, 1, 2)
POLICY = """
mode = "{mode}"
[actions]
critical = "block"
high = "block"
medium = "track"
low = "report"
[settings]
unfixed = "{unfixed}"
max_exception_days = 180
[tools.gitleaks]
default = "critical"
[tools.checkov]
default = "medium"
[tools.checkov.severity]
CKV_BAD = "high"
"""
EXCEPTION = """
[[exception]]
tool = "trivy"
id = "CVE-1"
owner = "someone"
reason = "not reachable"
expires = {expires}
{extra}
"""


def sarif(rule="CVE-1", score=None, level=None, text="", uri="app/a.py"):
    props = {} if score is None else {"security-severity": str(score)}
    result = {"ruleId": rule, "message": {"text": text},
              "locations": [{"physicalLocation": {"artifactLocation": {"uri": uri}}}]}
    if level:
        result["level"] = level
    return {"runs": [{"tool": {"driver": {"rules": [{"id": rule, "properties": props}]}}, "results": [result]}]}


class GateTest(unittest.TestCase):
    def run_gate(self, report, tool="trivy", mode="enforce", exceptions="", unfixed="track"):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / "p.toml").write_text(POLICY.format(mode=mode, unfixed=unfixed))
            (tmp / "e.toml").write_text(exceptions)
            if report is not None:
                (tmp / "r.sarif").write_text(report if isinstance(report, str) else json.dumps(report))
            self.out = io.StringIO()
            with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out), \
                    mock.patch.dict(os.environ):
                os.environ.pop("GITHUB_STEP_SUMMARY", None)
                return gate.main(["--policy", str(tmp / "p.toml"), "--exceptions", str(tmp / "e.toml"),
                                  "scan", tool, str(tmp / "r.sarif")], today=TODAY)

    def test_thresholds(self):
        for score, code in ((9.8, 1), (9.0, 1), (7.0, 1), (6.9, 0), (4.0, 0), (1.0, 0)):
            with self.subTest(score=score):
                self.assertEqual(self.run_gate(sarif(score=score)), code)

    def test_report_mode_never_blocks_on_findings(self):
        self.assertEqual(self.run_gate(sarif(score=9.8), mode="report"), 0)
        self.assertIn("would block", self.out.getvalue())
        self.assertNotIn("must be fixed", self.out.getvalue())

    def test_summary_says_what_each_number_means(self):
        self.run_gate(sarif(score=9.8))
        self.assertIn("### API image (`trivy`): ❌ failed", self.out.getvalue())
        self.assertIn("| 🔴 Critical | 1 | ❌ 1 must be fixed |", self.out.getvalue())
        self.assertIn("| 🟠 High | 0 | Nothing found |", self.out.getvalue())

    def test_sarif_level_is_used_without_a_score(self):
        self.assertEqual(self.run_gate(sarif(level="error"), tool="semgrep"), 1)
        self.assertEqual(self.run_gate(sarif(level="warning"), tool="semgrep"), 0)

    def test_tool_defaults_and_rule_overrides(self):
        self.assertEqual(self.run_gate(sarif(level="note"), tool="gitleaks"), 1)
        self.assertEqual(self.run_gate(sarif("CKV_OTHER", level="error"), tool="checkov"), 0)
        self.assertEqual(self.run_gate(sarif("CKV_BAD", level="error"), tool="checkov"), 1)

    def test_vulnerability_without_a_fix_is_tracked(self):
        self.assertEqual(self.run_gate(sarif(score=9.8, text="Package: a\nFixed Version: \nLink: x")), 0)
        self.assertEqual(self.run_gate(sarif(score=9.8, text="Package: a\nFixed Version: 1.2\nLink: x")), 1)

    def test_vulnerability_without_a_fix_blocks_when_the_policy_says_so(self):
        report = sarif(score=9.8, text="Package: a\nFixed Version: \nLink: x")
        self.assertEqual(self.run_gate(report, unfixed="block"), 1)
        accepted = EXCEPTION.format(expires="2027-03-01", extra="")
        self.assertEqual(self.run_gate(report, unfixed="block", exceptions=accepted), 0)

    def test_trivy_severity_tag_wins_over_the_score(self):
        report = sarif(score=8.1)
        report["runs"][0]["tool"]["driver"]["rules"][0]["properties"]["tags"] = ["security", "MEDIUM"]
        self.assertEqual(self.run_gate(report), 0)

    def test_zap_report(self):
        alert = {"alertRef": "1", "name": "x", "riskcode": "3", "count": "2", "instances": [{"uri": "http://a/"}]}
        self.assertEqual(self.run_gate({"@programName": "ZAP", "site": [{"alerts": [alert]}]}, tool="zap"), 1)
        alert["riskcode"] = "2"
        self.assertEqual(self.run_gate({"@programName": "ZAP", "site": [{"alerts": [alert]}]}, tool="zap"), 0)
        self.assertEqual(self.run_gate({"@programName": "ZAP", "site": []}, tool="zap", mode="report"), 2)

    def test_prowler_report(self):
        row = {"status_code": "FAIL", "severity": "High", "metadata": {"event_code": "s3_public"},
               "resources": [{"uid": "arn:aws:s3:::a"}], "status_detail": "x"}
        self.assertEqual(self.run_gate([row], tool="prowler"), 1)
        self.assertEqual(self.run_gate([{**row, "status_code": "PASS"}], tool="prowler"), 0)
        self.assertEqual(self.run_gate([{**row, "severity": "Medium"}], tool="prowler"), 0)
        self.assertEqual(self.run_gate([{**row, "severity": "Informational"}], tool="prowler"), 0)
        self.assertEqual(self.run_gate([{**row, "severity": "Odd"}], tool="prowler", mode="report"), 2)
        self.assertEqual(self.run_gate([], tool="prowler", mode="report"), 2)

    def test_exception_applies_to_its_tool_id_and_path_only(self):
        ok = EXCEPTION.format(expires="2027-03-01", extra='path = "app/*"')
        self.assertEqual(self.run_gate(sarif(score=9.8), exceptions=ok), 0)
        self.assertEqual(self.run_gate(sarif(score=9.8, uri="other/a.py"), exceptions=ok), 1)
        self.assertEqual(self.run_gate(sarif("CVE-2", score=9.8), exceptions=ok), 1)
        self.assertEqual(self.run_gate(sarif(score=9.8), tool="osv", exceptions=ok), 1)

    def test_bad_exceptions_fail_even_in_report_mode(self):
        cases = {
            "expired": EXCEPTION.format(expires="2027-01-01", extra=""),
            "more than 180": EXCEPTION.format(expires="2028-01-01", extra=""),
            "must be a date": EXCEPTION.format(expires='"soon"', extra=""),
            "missing owner": EXCEPTION.format(expires="2027-03-01", extra="").replace("someone", ""),
        }
        for message, text in cases.items():
            with self.subTest(message):
                self.assertEqual(self.run_gate(sarif(), mode="report", exceptions=text), 2)
                self.assertIn(message, self.out.getvalue())

    def test_exception_is_valid_on_its_last_day(self):
        text = EXCEPTION.format(expires="2027-01-02", extra="")
        self.assertEqual(self.run_gate(sarif(score=9.8), exceptions=text), 0)

    def test_broken_or_missing_report_is_never_a_pass(self):
        for report in (None, "", "not json", "{}", '{"runs": []}', '{"runs": [{"results": []}]}'):
            with self.subTest(report=report):
                self.assertEqual(self.run_gate(report, mode="report"), 2)

    def test_repository_policy_and_exceptions_are_well_formed(self):
        gate.load_policy(gate.ROOT / "policy.toml")


if __name__ == "__main__":
    unittest.main()
