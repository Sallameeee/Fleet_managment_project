# Handling findings

| Severity | What the check does | Suggested time to fix |
|---|---|---|
| Critical | Fails, unless excepted | 2 days |
| High | Fails, unless excepted | 7 days |
| Medium | Tracked in code scanning | 30 days |
| Low | Shown | When convenient |

Critical and High vulnerabilities with no released fix fail too. Until a fix exists, accept them with an [exception](exceptions.md), or set `unfixed = "track"` in `security/policy.toml` to show them without failing. The fix times are a starting point for the team to agree on.

## The report on your pull request

Every pull request gets one comment, "Security report", which updates after each push. It compares your branch with the branch you merge into:

- **Serious:** critical and high problems. When your pull request adds one, the `Security report` check turns red. Fix it before you merge.
- **Smaller:** medium and low ones. Good to fix, but they fail nothing.
- **Was already there:** old problems, as numbers only, because everyone can read the comment. The serious ones keep the separate scan checks (such as `osv / osv`) red, but not the `Security report` check.

For each new problem, the report says what is wrong, why it matters, where it is and how to fix it. The same problem in several places is one row. If a scanner's own text is hard to understand, add a simpler one for that rule to `security/plain-words.toml`.

The summary page behind a red scan check counts all problems in the project, old and new.

Problems are compared per rule and file, so moving or editing code doesn't make an old one yours. If you replace one problem with another of the same kind in the same file, the report doesn't notice, but the separate scan still does. A pull request from a fork has its report on the summary page of the run, because GitHub doesn't let it write comments.

## Fixing

1. Open Security → Code scanning, or run the tool with `DETAILS=1`.
2. Fix the cause:
   - **Dashboard package:** `npm update <name>` in `fleet-dashboard`, then `npm run build` and a look at the app. For a package inside another package, update the outer one.
   - **Python or system package:** rebuild the image. If it stays, raise the version in `requirements.txt` or the base image.
   - **Code, Terraform, workflow:** follow the rule's link in the finding.
   - **Secret:** replace it first, see [secret-rotation.md](secret-rotation.md). Deleting the line isn't enough.
3. Run the same scan again before pushing.

## False alarms

Check that it really is one, and have a second person agree for Critical and High. Then use the narrowest option:

1. **One place in the code:** `# nosemgrep: <rule-id>` with the reason, on that line.
2. **One secret:** add its fingerprint from the Gitleaks report to `.gitleaksignore`.
3. **Anything else:** an entry in `security/exceptions.toml` with a `path`.
4. Dismiss the alert in code scanning with the same reason. The two lists aren't connected.

Don't switch off a whole rule or folder because of one false alarm.
