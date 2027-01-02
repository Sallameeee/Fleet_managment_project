"""python3 -m unittest discover -s security/scripts -v"""

import json
import pathlib
import tempfile
import unittest

import gate
import pr_report


def finding(rule="r1", path="app/a.py", code="x = 1", text="Bad thing", severity="high", line=1, **rule_data):
    return {"id": rule, "severity": severity, "path": path, "line": line, "unfixed": False, "text": text,
            "action": "block" if severity in ("critical", "high") else "track", "rule": {"id": rule, **rule_data},
            "result": {"ruleId": rule, "message": {"text": text},
                       "locations": [{"physicalLocation": {"region": {"snippet": {"text": code}}}}]}}


def vulnerable(version, rule="CVE-1", fixed="2.0.1, 1.5.3", severity="high"):
    return finding(rule, "web/package-lock.json", "", f"Package 'next@{version}' is vulnerable to '{rule}'.", severity,
                   shortDescription={"text": f"{rule}: bad"}, help={"markdown": f"| Source | Package Name | Package Version |\n| lockfile | next | {version} |\n\n"
                                        f"| Id | Package Name | Fixed Version |\n| --- | --- | --- |\n| {rule} | next | {fixed} |\n"})


class SplitTest(unittest.TestCase):
    def new(self, head, base, tool="semgrep", renames=None):
        return pr_report.split(tool, head, base, renames or {})

    def test_old_problem_on_another_line_is_not_new(self):
        self.assertEqual(self.new([finding(line=90)], [finding(line=5)]), ([], 0))

    def test_old_problem_in_edited_code_is_not_new(self):
        self.assertEqual(self.new([finding(code="FROM a:2")], [finding(code="FROM a:1")]), ([], 0))

    def test_second_problem_of_the_same_kind_is_the_new_one(self):
        added = finding(code="y = 2", line=1)
        self.assertEqual(self.new([added, finding(line=9)], [finding(line=3)]), ([added], 0))

    def test_same_problem_in_another_file_is_new(self):
        added = finding(path="app/b.py")
        self.assertEqual(self.new([finding(), added], [finding()]), ([added], 0))

    def test_renamed_file_keeps_its_old_problems(self):
        self.assertEqual(self.new([finding(path="app/b.py")], [finding()], renames={"app/b.py": "app/a.py"}), ([], 0))

    def test_removed_problem_counts_as_fixed(self):
        self.assertEqual(self.new([], [finding(), finding("r2")]), ([], 2))

    def test_package_update_that_stays_vulnerable_is_not_new(self):
        self.assertEqual(self.new([vulnerable("1.5.2")], [vulnerable("1.5.0")], "osv"), ([], 0))


class CommentTest(unittest.TestCase):
    def comment(self, tool="semgrep", findings=(), leave_out=(), **values):
        with tempfile.TemporaryDirectory() as tmp:
            for name in pr_report.CHECKS:
                if name not in leave_out:
                    report = {"tool": name, "mode": "enforce", "fixed": 0, "old_serious": 0, "old_smaller": 0, "new": []}
                    if name == tool:
                        report |= {"new": [pr_report.describe(name, f) for f in findings], **values}
                    (pathlib.Path(tmp) / f"{name}.json").write_text(json.dumps(report))
            return pr_report.comment(pathlib.Path(tmp), "https://github.com/o/r/blob/abc", "abcdef123")

    def test_clean_pull_request(self):
        text, code = self.comment(old_serious=11, old_smaller=19)
        self.assertEqual(code, 0)
        self.assertIn("✅ no new serious problems", text)
        self.assertRegex(text, r"\| \*\*Source code\*\* \(`semgrep`\) \| [^|]+ \| None \| \*\*11 serious\*\*, 19 smaller \|")

    def test_new_problem_must_be_fixed(self):
        text, code = self.comment(findings=[finding(line=7, helpUri="https://semgrep.dev/r/x")])
        self.assertEqual(code, 1)
        self.assertIn("❌ 1 serious problem to fix", text)
        self.assertIn("Why it matters:", text)
        self.assertIn("[app/a.py:7](https://github.com/o/r/blob/abc/app/a.py#L7)", text)

    def test_smaller_problem_or_report_mode_does_not_fail(self):
        self.assertEqual(self.comment(findings=[finding(severity="medium")])[1], 0)
        text, code = self.comment(findings=[finding()], mode="report")
        self.assertEqual(code, 0)
        self.assertIn("⚠️ 1 serious problem added, not blocking", text)
        self.assertNotIn("no serious", text)

    def test_same_problem_in_many_places_is_one_row(self):
        text, _ = self.comment(findings=[finding(path=f"app/{n}.py") for n in range(8)])
        self.assertIn("❌ 8 serious problems to fix", text)
        self.assertEqual(text.count("**Unsafe code**"), 1)
        self.assertIn("8 places:", text)
        self.assertIn("…and 3 more", text)

    def test_known_rule_is_explained_in_simple_words(self):
        text, _ = self.comment("checkov", [finding("CKV_DOCKER_3", text="Ensure that a user has been created")])
        self.assertIn("The container runs as root", text)
        self.assertNotIn("Ensure that", text)
        text, _ = self.comment("zizmor", [finding("zizmor/unpinned-uses", text="unpinned action reference")])
        self.assertIn("Write the full commit SHA instead", text)

    def test_missing_scan_is_never_shown_as_clean(self):
        text, code = self.comment(leave_out=("osv",))
        self.assertEqual(code, 2)
        self.assertNotIn("✅", text)
        self.assertIn("Could not check:** Packages", text)
        self.assertEqual(self.comment(findings=[finding()], leave_out=("osv",))[1], 1)

    def test_secret_value_is_never_shown(self):
        for tool in ("gitleaks", "trivy"):
            leak = finding("aws-key", "app/.env", "KEY=hunter2", "aws-key found: hunter2", shortDescription={"text": "AWS key"})
            text, code = self.comment(tool, [leak])
            self.assertEqual(code, 1)
            self.assertNotIn("hunter2", text)
            self.assertIn("AWS key", text)

    def test_one_row_per_package_with_the_version_that_fixes_all(self):
        found = [vulnerable("1.5.0", "CVE-1", "2.0.1, 1.5.3"), vulnerable("1.5.0", "CVE-2", "1.5.10", "critical")]
        text, _ = self.comment("osv", found)
        self.assertIn("❌ 1 serious problem to fix", text)
        self.assertIn("next 1.5.0 has 2 known security problems, for example: CVE-2: bad", text)
        self.assertIn("Update to 1.5.10 or newer.", text)

    def test_file_names_and_messages_cannot_break_out_of_the_table(self):
        text, _ = self.comment(findings=[finding(path="a|b](http://evil)\n@team.py", text="<img src=x> | @team `x`")])
        row = next(line for line in text.splitlines() if line.startswith("| 🟠 High"))
        self.assertNotIn("<img", row)
        self.assertNotIn("@team", row)
        self.assertNotRegex(row, r"(?<!\\)\]\(http://evil")
        self.assertEqual(len([c for c in row.replace("\\|", "") if c == "|"]), 5)


class RepositoryTest(unittest.TestCase):
    def test_every_check_is_scanned_on_pull_requests(self):
        workflow = (gate.ROOT.parent / ".github/workflows/security-pr.yml").read_text()
        self.assertIn(f"tool: [{', '.join(pr_report.CHECKS)}]", workflow)

    def test_every_rule_with_its_own_severity_has_simple_words(self):
        rules = gate.load_policy(gate.ROOT / "policy.toml")["tools"]["checkov"]["severity"]
        self.assertEqual(set(rules) - set(pr_report.PLAIN_WORDS["checkov"]), set())
        self.assertEqual(set(pr_report.PLAIN_WORDS) - set(pr_report.CHECKS), set())
        for rules in pr_report.PLAIN_WORDS.values():
            for rule, words in rules.items():
                self.assertEqual(len(words), 2, rule)
                self.assertNotRegex("".join(words), r"[|\n<@]", rule)  # they go into a table as they are


if __name__ == "__main__":
    unittest.main()
