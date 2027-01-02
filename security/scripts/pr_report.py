#!/usr/bin/env python3
"""The security report on a pull request: which problems does it add?

    pr_report.py compare <tool> <sarif> --base <commit> [--base-report <sarif>] --out <json>
    pr_report.py comment <folder>         Markdown from all the JSON files

`comment` exits 0 when nothing must be fixed, 1 when the pull request adds a
problem that the policy blocks, 2 when a scan is missing.

The comment is public. Values of secrets never get into it, and problems that
were there before appear only as numbers. Standard library only.
"""

import argparse
import collections
import html
import json
import os
import pathlib
import re
import subprocess
import sys
import textwrap
import urllib.parse

import gate

CHECKS = {
    "gitleaks": "Passwords and keys",
    "semgrep": "Source code",
    "osv": "Packages",
    "trivy": "API image",
    "checkov": "Docker, Terraform, workflow settings",
    "zizmor": "Workflow security",
    "actionlint": "Workflow mistakes",
}
# For scanners whose report has no link to an explanation.
DOCS = {
    "checkov": "https://www.checkov.io/5.Policy%20Index/all.html",
    "actionlint": "https://github.com/rhysd/actionlint/blob/main/docs/checks.md",
}
MAX_ROWS = 30


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def package_of(tool, finding):
    """(name, installed version), or None when the finding isn't about a package."""
    pattern = {"osv": r"Package '(.+)@([^@']+)'",
               "trivy": r"Package: (.+)\nInstalled Version: (.*)"}.get(tool)
    match = re.match(pattern, finding["result"]["message"]["text"]) if pattern else None
    return match.groups() if match else None


def fixed_versions(tool, finding, name):
    if tool == "trivy":
        found = re.search(r"^Fixed Version: (.+)$", finding["result"]["message"]["text"], re.M)
    else:
        # Another table with the same columns lists the installed versions.
        table = finding["rule"].get("help", {}).get("markdown", "").rpartition("Fixed Version |")[2]
        found = re.search(rf"^\|[^|]+\| {re.escape(name)} \| ([^|]+) \|$", table, re.M)
    return [v.strip() for v in found[1].split(",") if re.search(r"\d", v)] if found else []


def number(version):
    return tuple(map(int, version.split("."))) if re.fullmatch(r"\d+(\.\d+)*", version) else None


def smallest_update(installed, fixed):
    """The nearest fixed version above the installed one."""
    now = number(installed)
    higher = [v for v in fixed if now and number(v) and number(v) > now]
    return min(higher, key=number) if higher else ", ".join(fixed)


def place(tool, finding, renames):
    """Where a finding is, without line or version: both change by themselves."""
    package = package_of(tool, finding)
    path = "" if tool == "trivy" and package else renames.get(finding["path"], finding["path"])
    return finding["id"], path, package[0] if package else ""


def first_line(finding):
    region = finding["result"].get("locations", [{}])[0].get("physicalLocation", {}).get("region", {})
    return (region.get("snippet", {}).get("text", "").strip().splitlines() or [""])[0].strip()


def split(tool, head, base, renames):
    """Return (new findings, number of fixed ones).

    Counted per rule and file, so moving or editing code around an old problem
    doesn't make it new. When a file has more than before, those whose code
    wasn't there yet are the new ones.
    """
    before = collections.defaultdict(list)
    now = collections.defaultdict(list)
    for f in base:
        before[place(tool, f, {})].append(f)
    for f in head:
        now[place(tool, f, renames)].append(f)
    new = []
    for key, found in now.items():
        extra = len(found) - len(before[key])
        if extra > 0:
            known = {first_line(f) for f in before[key]}
            new += sorted(found, key=lambda f: first_line(f) in known)[:extra]
    return new, sum(max(0, len(found) - len(now[key])) for key, found in before.items())


def describe(tool, f):
    """Only what may be shown in public."""
    rule = f["rule"]
    title = rule.get("shortDescription", {}).get("text") or f["id"]
    if tool not in ("gitleaks", "osv", "trivy"):  # the message of these may quote the secret
        title = " ".join(f["result"]["message"]["text"].split())
    out = {"id": f["id"], "severity": f["severity"], "action": f["action"], "title": textwrap.shorten(title, 240, placeholder=" …"),
           "path": f["path"], "line": f["line"], "link": rule.get("helpUri") or DOCS.get(tool, "")}
    if package := package_of(tool, f):
        name, version = package
        out |= {"package": name, "version": version,
                "update": smallest_update(version, fixed_versions(tool, f, name))}
    return out


def compare(args):
    policy = gate.load_policy(gate.ROOT / "policy.toml")
    exceptions = gate.load_exceptions(gate.ROOT / "exceptions.toml",
                                      policy["settings"].get("max_exception_days", 180), gate.dt.date.today())
    tool_policy = policy.get("tools", {}).get(args.tool, {})
    head = gate.read_findings(args.report, tool_policy)
    mode, _ = gate.decide(args.tool, head, policy, exceptions)
    if args.tool == "gitleaks":
        commits = set(git("rev-list", f"{args.base}..HEAD").split())
        new = [f for f in head if f["result"]["partialFingerprints"]["commitSha"] in commits]
        fixed = 0
    else:
        moved = git("diff", "--name-status", "-z", "-M", "--diff-filter=R", args.base, "HEAD").split("\0")
        renames = {moved[i + 2]: moved[i + 1] for i in range(0, len(moved) - 2, 3)}
        new, fixed = split(args.tool, head, gate.read_findings(args.base_report, tool_policy), renames)
    ids = {id(f) for f in new}
    old = collections.Counter("block" if f["action"] == "block" else "other"
                              for f in head if id(f) not in ids and f["action"] != "excepted")
    args.out.write_text(json.dumps({
        "tool": args.tool, "mode": mode, "fixed": fixed, "old_block": old["block"], "old_other": old["other"],
        "new": [describe(args.tool, f) for f in new if f["action"] != "excepted"]}, indent=1), "utf-8")
    print(f"{args.tool}: {len(new)} new, {fixed} fixed, {sum(old.values())} old")
    return 0


def md(text):
    """Text from a report or a file name, made harmless inside a Markdown table."""
    text = html.escape(" ".join(str(text).split()), quote=False)
    return re.sub(r"([\\`*_\[\]|~])", r"\\\1", text).replace("@", "@<!-- -->")


def rows_of(report):
    """One row per finding; one per package, however many vulnerabilities it has."""
    rows, packages = [], collections.defaultdict(list)
    for f in report["new"]:
        if "package" in f:
            packages[f["package"], f["version"], f["path"]].append(f)
        else:
            advice = ("Replace this secret first, then remove it: everyone can read the git history."
                      if report["tool"] in ("gitleaks", "trivy") else
                      f"See [{md(f['id'].rsplit('.', 1)[-1])}]({f['link']})" if f["link"] else f"See {md(f['id'])}")
            rows.append({**f, "what": md(f["title"]), "advice": advice, "in_image": report["tool"] == "trivy"})
    for (name, version, path), found in packages.items():
        worst = min(found, key=lambda f: gate.SEVERITIES.index(f["severity"]))
        updates = {f["update"] for f in found if f["update"]}
        best = max(updates, key=number) if updates and all(map(number, updates)) else " / ".join(sorted(updates))
        some = "" if all(f["update"] for f in found) else " That leaves problems with no fix yet."
        count = "1 known vulnerability" if len(found) == 1 else f"{len(found)} known vulnerabilities"
        rows.append({**worst, "path": "" if report["tool"] == "trivy" else path, "line": 0,
                     "action": "block" if any(f["action"] == "block" for f in found) else worst["action"],
                     "what": f"**{md(name)} {md(version)}**: {count}, such as: {md(worst['title'])}",
                     "advice": f"Update to {md(best)} or newer.{some}" if best else "No fixed version yet"})
    return rows


def table(rows, url):
    lines = ["| Severity | Problem | Where | What to do |", "|---|---|---|---|"]
    for r in rows[:MAX_ROWS]:
        where = f"API image {md(r['path'])}".strip()
        if r["path"] and not r.get("in_image"):
            line = f"#L{r['line']}" if r["line"] else ""
            name = md(r["path"]) + (f":{r['line']}" if r["line"] else "")
            where = f"[{name}]({url}/{urllib.parse.quote(r['path'])}{line})"
        lines.append(f"| {r['severity'].capitalize()} | {r['what']} | {where} | {r['advice']} |")
    if len(rows) > MAX_ROWS:
        lines.append(f"\n…and {len(rows) - MAX_ROWS} more, under Security → Code scanning.")
    return lines


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def comment(folder, url, sha):
    """Return (Markdown, exit code)."""
    reports, missing = {}, []
    for tool in CHECKS:
        try:
            reports[tool] = json.loads((folder / f"{tool}.json").read_text("utf-8"))
        except (OSError, ValueError):
            missing.append(tool)
    rows = [{**r, "fails": r["action"] == "block" and rep["mode"] == "enforce"}
            for rep in reports.values() for r in rows_of(rep)]
    rows.sort(key=lambda r: gate.SEVERITIES.index(r["severity"]))
    must = [r for r in rows if r["fails"]]
    minor = [r for r in rows if not r["fails"]]
    fixed = sum(r["fixed"] for r in reports.values())

    title = (f"❌ {plural(len(must), 'problem')} to fix" if must else
             "⚠️ not complete" if missing else "✅ nothing to fix")
    lines = [f"## Security report: {title}", ""]
    if missing:
        lines += [f"**Could not check:** {', '.join(CHECKS[t] for t in missing)}. Open the failed check for the "
                  "reason. This report says nothing about them.", ""]
    if must:
        lines += ["### Added by this pull request: must be fixed", "", *table(must, url), ""]
    elif not missing:
        lines += ["This pull request adds no critical or high problems.", ""]
    if minor:
        lines += [f"<details><summary>{plural(len(minor), 'smaller problem')} added, good to fix</summary>", "",
                  *table(minor, url), "", "</details>", ""]
    if fixed:
        lines += [f"🎉 This pull request also removes {plural(fixed, 'old problem')}.", ""]
    lines += ["### All checks", "", "| Check | New, must fix | New, smaller | Old, must fix | Old, smaller |",
              "|---|---|---|---|---|"]
    for tool, name in CHECKS.items():
        if tool in missing:
            lines.append(f"| {name} (`{tool}`) | ⚠️ not checked | | | |")
            continue
        rep = reports[tool]
        added = rows_of(rep)
        block = sum(r["action"] == "block" for r in added)
        lines.append(f"| {name} (`{tool}`) | {block} | {len(added) - block} "
                     f"| {rep['old_block']} | {rep['old_other']} |")
    lines += ["", "**Old** problems were there before this pull request. They keep the separate scan checks red, but "
              "not the `Security report` check.", "",
              f"<sub>Checked commit {sha[:7]}. This comment updates after each push. "
              f"[Fixing problems and false alarms]({url}/security/documentation/findings.md)</sub>", ""]
    return "\n".join(lines), 1 if must else 2 if missing else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    cmp = sub.add_parser("compare")
    cmp.add_argument("tool", choices=CHECKS)
    cmp.add_argument("report", type=pathlib.Path)
    cmp.add_argument("--base", required=True)
    cmp.add_argument("--base-report", type=pathlib.Path)
    cmp.add_argument("--out", type=pathlib.Path, required=True)
    com = sub.add_parser("comment")
    com.add_argument("folder", type=pathlib.Path)
    args = parser.parse_args(argv)
    if args.command == "compare":
        try:
            return compare(args)
        except gate.GateError as exc:
            print(f"Security gate error:\n{exc}", file=sys.stderr)
            return 2
    sha = os.getenv("HEAD_SHA", "HEAD")
    repo = f"{os.getenv('GITHUB_SERVER_URL', 'https://github.com')}/{os.getenv('GITHUB_REPOSITORY', 'owner/repo')}"
    text, code = comment(args.folder, f"{repo}/blob/{sha}", sha)
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
