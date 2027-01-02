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
import tomllib
import urllib.parse

import gate

# Check: what one of its problems is called, and why it matters.
CHECKS = {
    "gitleaks": ("Password or key in the code", "Everyone who can see the repository can read it and use it."),
    "semgrep": ("Unsafe code", "Code like this can let an attacker read or change data."),
    "osv": ("Package with a known security hole", "The hole is public, so attackers may know how to use it."),
    "trivy": ("API image with a known security hole", "The hole is public, and the API runs inside this image."),
    "checkov": ("Unsafe setting", "It can make a server, container or workflow easier to attack or less reliable."),
    "zizmor": ("Unsafe workflow", "Workflows can hold keys and deploy the app, so attackers look for weak ones."),
    "actionlint": ("Mistake in a workflow", "The workflow can fail, or do something you didn't plan."),
}
PLAIN_WORDS = tomllib.loads((gate.ROOT / "plain-words.toml").read_text("utf-8"))
# For scanners whose report has no link to an explanation: a list of all rules.
DOCS = {
    "checkov": "https://www.checkov.io/5.Policy%20Index/all.html",
    "actionlint": "https://github.com/rhysd/actionlint/blob/main/docs/checks.md",
}
SERIOUS = ("critical", "high")
MAX_ROWS = 30
MAX_PLACES = 5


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
    old = collections.Counter("serious" if f["severity"] in SERIOUS else "smaller"
                              for f in head if id(f) not in ids and f["action"] != "excepted")
    args.out.write_text(json.dumps({
        "tool": args.tool, "mode": mode, "fixed": fixed, "old_serious": old["serious"], "old_smaller": old["smaller"],
        "new": [describe(args.tool, f) for f in new if f["action"] != "excepted"]}, indent=1), "utf-8")
    print(f"{args.tool}: {len(new)} new, {fixed} fixed, {sum(old.values())} old")
    return 0


def md(text):
    """Text from a report or a file name, made harmless inside a Markdown table."""
    text = html.escape(" ".join(str(text).split()), quote=False)
    return re.sub(r"([\\`*_\[\]|~])", r"\\\1", text).replace("@", "@<!-- -->")


def explain(headline, text, why):
    return f"**{headline}**<br>{text}<br><sub>Why it matters: {why}</sub>"


def in_plain_words(tool, f):
    """What is wrong and how to fix it, for a finding that isn't about a package."""
    if tool in ("gitleaks", "trivy"):
        return md(f["title"]), "Replace this secret first, then remove it: everyone can read the git history."
    rule = re.split(r"[./]", f["id"])[-1]
    name = f"[{md(rule)}]({f['link']})" if f["link"] else md(rule)
    if words := PLAIN_WORDS.get(tool, {}).get(rule):
        return words[0], f"{words[1]} (Rule: {name})"
    return md(f["title"]), f"See the rule: {name}"


def rows_of(report):
    """One row per finding; one per package, however many vulnerabilities it has."""
    tool = report["tool"]
    headline, why = CHECKS[tool]
    rows, packages = [], collections.defaultdict(list)
    for f in report["new"]:
        if "package" in f:
            packages[f["package"], f["version"], f["path"]].append(f)
            continue
        if tool == "trivy":  # the only other thing it finds in an image
            headline, why = "Password or key in the API image", "Everyone who can download the image can read it."
        text, advice = in_plain_words(tool, f)
        rows.append({**f, "what": explain(headline, text, why), "advice": advice, "in_image": tool == "trivy"})
    headline, why = CHECKS[tool]
    for (name, version, path), found in packages.items():
        worst = min(found, key=lambda f: gate.SEVERITIES.index(f["severity"]))
        updates = {f["update"] for f in found if f["update"]}
        best = max(updates, key=number) if updates and all(map(number, updates)) else " / ".join(sorted(updates))
        some = "" if all(f["update"] for f in found) else " That leaves problems with no fix yet."
        text = (f"{md(name)} {md(version)} has {plural(len(found), 'known security problem')}, "
                f"for example: {md(worst['title'])}")
        rows.append({**worst, "path": "" if tool == "trivy" else path, "line": 0,
                     "action": "block" if any(f["action"] == "block" for f in found) else worst["action"],
                     "what": explain(headline, text, why),
                     "advice": f"Update to {md(best)} or newer.{some}" if best else "No fixed version yet"})
    return rows


def place_link(r, url):
    if not r["path"] or r.get("in_image"):
        return f"API image {md(r['path'])}".strip()
    line = f"#L{r['line']}" if r["line"] else ""
    name = md(r["path"]) + (f":{r['line']}" if r["line"] else "")
    return f"[{name}]({url}/{urllib.parse.quote(r['path'])}{line})"


def table(rows, url):
    """The same problem in several places is one row."""
    same = collections.defaultdict(list)
    for r in rows:
        same[gate.LABELS[r["severity"]], r["what"], r["advice"]].append(place_link(r, url))
    lines = ["| How serious | What is wrong | Where | How to fix it |", "|---|---|---|---|"]
    for (label, what, advice), places in list(same.items())[:MAX_ROWS]:
        where = "<br>".join(places[:MAX_PLACES])
        if len(places) > MAX_PLACES:
            where = f"{len(places)} places:<br>{where}<br>…and {len(places) - MAX_PLACES} more"
        lines.append(f"| {label} | {what} | {where} | {advice} |")
    if len(same) > MAX_ROWS:
        lines.append(f"\n…and {len(same) - MAX_ROWS} more, under Security → Code scanning.")
    return lines


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def count(serious, smaller, mark=""):
    """A table cell, such as "11 serious, 19 smaller"."""
    parts = [f"{mark}**{serious} serious**"] * bool(serious) + [f"{smaller} smaller"] * bool(smaller)
    return ", ".join(parts) or "None"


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

    allowed = sum(r["severity"] in SERIOUS for r in minor)
    title = (f"❌ {plural(len(must), 'serious problem')} to fix" if must else "⚠️ not complete" if missing else
             f"⚠️ {plural(allowed, 'serious problem')} added, not blocking" if allowed else "✅ no new serious problems")
    lines = [f"## Security report: {title}", ""]
    if missing:
        lines += [f"**Could not check:** {', '.join(gate.CHECKS[t][0] for t in missing)}. Open the failed check for the "
                  "reason. This report says nothing about them.", ""]
    if must:
        lines += ["### Fix these before you merge", "", "This pull request adds them.", "", *table(must, url), ""]
    elif not missing and not allowed:
        lines += ["This pull request adds no serious security problems.", ""]
    if minor:
        kind = "problem" if allowed else "smaller problem"
        lines += [f"<details><summary>{plural(len(minor), kind)} added: good to fix, but not blocking</summary>", "",
                  *table(minor, url), "", "</details>", ""]
    if fixed:
        lines += [f"🎉 This pull request also removes {plural(fixed, 'old problem')}.", ""]
    lines += ["### What we checked", "", "| Check | What it looks for | Added by this pull request | Was already there |",
              "|---|---|---|---|"]
    for tool in CHECKS:
        name, looks_for = gate.CHECKS[tool]
        if tool in missing:
            lines.append(f"| **{name}** (`{tool}`) | {looks_for} | ⚠️ Not checked | ⚠️ Not checked |")
            continue
        rep = reports[tool]
        added = rows_of(rep)
        serious = sum(r["severity"] in SERIOUS for r in added)
        lines.append(f"| **{name}** (`{tool}`) | {looks_for} | {count(serious, len(added) - serious, '❌ ')} "
                     f"| {count(rep['old_serious'], rep['old_smaller'])} |")
    lines += ["", "- **Serious** (critical or high): an attacker could do real damage with it. A new one must be fixed "
              "before merging.",
              "- **Smaller** (medium or low): good to fix, but it stops nothing.",
              "- **Was already there**: old problems, not caused by this pull request. The serious ones turn the separate "
              "scan checks red, but not this report. "
              f"[How to see and fix them]({url}/security/documentation/findings.md#fixing)", "",
              f"<sub>Checked commit {sha[:7]}. This comment updates after each push. "
              f"[Is a result wrong?]({url}/security/documentation/findings.md#false-alarms)</sub>", ""]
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
