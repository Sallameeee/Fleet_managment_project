# Security layer

Free, open-source scanners for this repository, run by GitHub Actions and runnable on any computer with Docker. Nothing here needs Kubernetes, a paid service or a dedicated server.

**Enforced:** a Critical or High finding fails its check, even when no fix has been released yet. Medium and Low findings are only shown. A scanner that can't run, or an expired exception, also fails the check.

| I want to… | Read |
|---|---|
| Switch on what needs a setting or an account | [setup.md](documentation/setup.md) |
| Run a scan on my computer | [running.md](documentation/running.md) |
| Understand the parts and how they connect | [architecture.md](documentation/architecture.md) |
| Fix a finding, or handle a false alarm | [findings.md](documentation/findings.md) |
| Accept a risk for a limited time | [exceptions.md](documentation/exceptions.md) |
| Replace a leaked or old secret | [secret-rotation.md](documentation/secret-rotation.md) |
| Monitor a server | [falco/README.md](falco/README.md) |
| Check the AWS account | [prowler/README.md](prowler/README.md) |
| Know what is still open | [risks.md](documentation/risks.md) |

| Path | Content |
|---|---|
| `policy.toml` | Report or enforce, and what each severity does |
| `exceptions.toml` | Accepted findings, each with owner, reason and expiry date |
| `tools.env` | Exact version and digest of every scanner |
| `scripts/` | The commands CI runs |
| Other folders | Settings of one tool each |
