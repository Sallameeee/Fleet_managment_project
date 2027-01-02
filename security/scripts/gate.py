#!/usr/bin/env python3
"""Apply security/policy.toml and security/exceptions.toml to a scanner report.

    gate.py check                         validate the policy and the exceptions
    gate.py scan <tool> <report>          count the findings and decide

--details also prints each finding. CI leaves it off: this repository's logs are
public. Exit codes: 0 pass, 1 blocked, 2 broken report, policy or exception.
Standard library only (Python 3.11+).
"""

import argparse
import datetime as dt
import fnmatch
import json
import os
import pathlib
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEVERITIES = ("critical", "high", "medium", "low")
ACTIONS = ("block", "track", "report")
MODES = ("report", "enforce")
LEVELS = {"error": "high", "warning": "medium", "note": "low", "none": "low"}
REQUIRED = ("tool", "id", "owner", "reason", "expires")
LABELS = {"critical": "🔴 Critical", "high": "🟠 High", "medium": "🟡 Medium", "low": "🔵 Low"}
# Tool: its name for people, and what it looks for.
CHECKS = {
    "gitleaks": ("Passwords and keys", "Passwords and keys saved in the code or its history"),
    "semgrep": ("Source code", "Unsafe code in the API, the dashboard and the scripts"),
    "osv": ("Packages", "Packages we use that have known security holes"),
    "trivy": ("API image", "Known security holes inside the Docker image of the API"),
    "checkov": ("Docker, Terraform, workflow settings", "Unsafe settings of containers, servers and workflows"),
    "zizmor": ("Workflow security", "GitHub workflows that an attacker could misuse"),
    "actionlint": ("Workflow mistakes", "GitHub workflows that are written wrong"),
    "zap": ("Running website", "Weak points that are visible from outside in the running app"),
    "prowler": ("AWS account", "Unsafe settings in the AWS account"),
}


class GateError(Exception):
    """The gate can't give a trustworthy answer."""


def load_policy(path):
    policy = tomllib.loads(path.read_text("utf-8"))
    for mode in [policy.get("mode"), *(t["mode"] for t in policy.get("tools", {}).values() if "mode" in t)]:
        if mode not in MODES:
            raise GateError(f"policy: mode must be one of {MODES}, not {mode!r}")
    for sev in SEVERITIES:
        if policy.get("actions", {}).get(sev) not in ACTIONS:
            raise GateError(f"policy: actions.{sev} must be one of {ACTIONS}")
    if policy.get("settings", {}).get("unfixed") not in ACTIONS:
        raise GateError(f"policy: settings.unfixed must be one of {ACTIONS}")
    for name, tool in policy.get("tools", {}).items():
        for sev in [tool.get("default", "low"), *tool.get("severity", {}).values()]:
            if sev not in SEVERITIES:
                raise GateError(f"policy: tools.{name}: unknown severity {sev!r}")
    return policy


def load_exceptions(path, max_days, today):
    entries = tomllib.loads(path.read_text("utf-8")).get("exception", [])
    problems = []
    for n, e in enumerate(entries, 1):
        label = f"exception {n} ({e.get('id', '?')})"
        missing = [k for k in REQUIRED if not str(e.get(k, "")).strip()]
        if missing:
            problems.append(f"{label}: missing {', '.join(missing)}")
            continue
        expires = e["expires"]
        if type(expires) is not dt.date:
            problems.append(f"{label}: expires must be a date such as 2027-03-31, without quotes")
        elif expires < today:
            problems.append(f"{label}: expired on {expires}; owner {e['owner']} must fix or renew it")
        elif (expires - today).days > max_days:
            problems.append(f"{label}: expires more than {max_days} days from now")
    if problems:
        raise GateError("\n".join(problems))
    return entries


def severity_of(tool_policy, rule, result):
    override = tool_policy.get("severity", {}).get(result.get("ruleId"))
    if override:
        return override
    # Trivy tags each rule with the severity its vendor data gives; its score can
    # come from another source and disagree, so the tag wins.
    tags = [t.lower() for t in rule.get("properties", {}).get("tags", []) if t.lower() in SEVERITIES]
    if tags:
        return tags[0]
    score = rule.get("properties", {}).get("security-severity")
    if score is not None:
        score = float(score)
        return "critical" if score >= 9 else "high" if score >= 7 else "medium" if score >= 4 else "low"
    if "default" in tool_policy:
        return tool_policy["default"]
    level = result.get("level") or rule.get("defaultConfiguration", {}).get("level") or "warning"
    return LEVELS.get(level, "medium")


def has_no_fix(text):
    # Trivy writes "Fixed Version: " and leaves it empty when no fix exists.
    return any(line.startswith("Fixed Version:") and not line.split(":", 1)[1].strip()
               for line in text.splitlines())


def zap_findings(sites):
    risks = {"3": "high", "2": "medium", "1": "low", "0": "low"}
    return [{"id": a["alertRef"], "severity": risks[a["riskcode"]], "line": 0, "unfixed": False,
             "path": (a.get("instances") or [{}])[0].get("uri", ""), "text": f"{a['name']} ({a['count']} places)"}
            for site in sites for a in site["alerts"]]


def prowler_findings(rows):
    if not rows:
        raise ValueError("Prowler checked nothing")
    return [{"id": r["metadata"]["event_code"], "line": 0, "unfixed": False,
             "severity": {"informational": "low"}.get(r["severity"].lower(), r["severity"].lower()),
             "path": (r.get("resources") or [{}])[0].get("uid", ""), "text": r.get("status_detail") or ""}
            for r in rows if r["status_code"] == "FAIL"]


def read_findings(report, tool_policy):
    try:
        data = json.loads(report.read_text("utf-8"))
        if isinstance(data, list):  # Prowler's OCSF format
            findings = prowler_findings(data)
            if unknown := {f["severity"] for f in findings} - set(SEVERITIES):
                raise ValueError(f"unknown severity {sorted(unknown)}")
            return findings
        if "@programName" in data:  # ZAP's own JSON format
            if not data["site"]:
                raise ValueError("ZAP reached no site")
            return zap_findings(data["site"])
        runs = data["runs"]
        if not runs:
            raise ValueError("no runs")
        findings = []
        for run in runs:
            rules = {r["id"]: r for r in run["tool"]["driver"].get("rules") or []}
            for res in run.get("results") or []:
                loc = ((res.get("locations") or [{}])[0]).get("physicalLocation", {})
                rule = rules.get(res["ruleId"], {})
                text = res.get("message", {}).get("text", "")
                findings.append({
                    "id": res["ruleId"],
                    "severity": severity_of(tool_policy, rule, res),
                    "path": loc.get("artifactLocation", {}).get("uri", ""),
                    "line": loc.get("region", {}).get("startLine", 0),
                    "unfixed": has_no_fix(text),
                    "text": " ".join(text.split())[:200],
                    "result": res,  # for pr_report.py
                    "rule": rule,
                })
        return findings
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise GateError(f"{report}: not a usable report ({type(exc).__name__}: {exc})") from exc


def is_excepted(tool, finding, exceptions):
    return any(e["tool"] == tool and e["id"] == finding["id"]
               and fnmatch.fnmatchcase(finding["path"], e.get("path", "*"))
               for e in exceptions)


def decide(tool, findings, policy, exceptions):
    """Set each finding's action; return (mode, number that would block)."""
    for f in findings:
        action = policy["actions"][f["severity"]]
        if action == "block" and f["unfixed"]:
            action = policy["settings"]["unfixed"]
        f["action"] = "excepted" if is_excepted(tool, f, exceptions) else action
    mode = policy.get("tools", {}).get(tool, {}).get("mode", policy["mode"])
    return mode, sum(f["action"] == "block" for f in findings)


def summary(tool, findings, mode, blocking):
    name, looks_for = CHECKS.get(tool, (tool, ""))
    fails = bool(blocking) and mode == "enforce"
    lines = [f"### {name} (`{tool}`): {'❌ failed' if fails else '✅ passed'}", "", f"**What it looks for:** {looks_for}", "",
             "| How serious | Found | What it means |", "|---|---|---|"]
    for sev in SEVERITIES:
        acts = [f["action"] for f in findings if f["severity"] == sev]
        means = {"❌ {} must be fixed" if mode == "enforce" else "{} would block in enforce mode": acts.count("block"),
                 "{} good to fix, but not blocking": acts.count("track") + acts.count("report"),
                 "{} accepted for now in `security/exceptions.toml`": acts.count("excepted")}
        lines.append(f"| {LABELS[sev]} | {len(acts)} | "
                     f"{'<br>'.join(text.format(n) for text, n in means.items() if n) or 'Nothing found'} |")
    if os.getenv("GITHUB_EVENT_NAME") == "pull_request":
        lines += ["", "This counts **all** problems in the project, also the old ones. The **Security report** comment on "
                  "the pull request shows only the ones that it adds."]
    if findings:
        lines += ["", "How to see and fix each one: `security/documentation/findings.md`"]
    return "\n".join([*lines, ""])


def main(argv=None, today=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--policy", type=pathlib.Path, default=ROOT / "policy.toml")
    parser.add_argument("--exceptions", type=pathlib.Path, default=ROOT / "exceptions.toml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    scan = sub.add_parser("scan")
    scan.add_argument("tool")
    scan.add_argument("report", type=pathlib.Path)
    scan.add_argument("--details", action="store_true")
    args = parser.parse_args(argv)
    try:
        policy = load_policy(args.policy)
        exceptions = load_exceptions(args.exceptions, policy["settings"].get("max_exception_days", 180),
                                     today or dt.date.today())
        if args.command == "check":
            print(f"Policy valid (mode: {policy['mode']}), {len(exceptions)} active exceptions.")
            return 0
        findings = read_findings(args.report, policy.get("tools", {}).get(args.tool, {}))
    except (GateError, OSError, tomllib.TOMLDecodeError) as exc:
        print(f"Security gate error:\n{exc}", file=sys.stderr)
        return 2
    mode, blocking = decide(args.tool, findings, policy, exceptions)
    text = summary(args.tool, findings, mode, blocking)
    print(text)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write(text + "\n")
    if args.details:
        for f in sorted(findings, key=lambda f: SEVERITIES.index(f["severity"])):
            print(f"{f['severity']:8} {f['action']:8} {f['id']}  {f['path']}:{f['line']}  {f['text']}")
    return 1 if mode == "enforce" and blocking else 0


if __name__ == "__main__":
    sys.exit(main())
