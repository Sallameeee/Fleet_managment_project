# Security architecture

```
pull request: security-pr.yml  /  main and schedule: the other security-*.yml
  └─► security-scan.yml ─► scripts/scan.sh ─► scanner container
                                                 └─► SARIF report ─► scripts/gate.py
                                                       │               ├ policy.toml
                                                       │               └ exceptions.toml
                                                       ├─► GitHub code scanning (private)
                                                       └─► pull request: compare with the base branch
                                                             └─► scripts/pr_report.py ─► one comment

push to main (backend)
  └─ backend-container.yml: build ► test ► push to Docker Hub ► sign ► signed SBOM
       └─ deploy-railway.yml: verify signature ► redeploy on Railway
```

## Tools

On a pull request, `security-pr` runs the first seven tools.

| Tool | Licence | Job | Workflow | When |
|---|---|---|---|---|
| Gitleaks | MIT | Passwords and keys in the git history | `security-secrets` | PR, main, weekly |
| Semgrep CE | LGPL-2.1 | Unsafe source code | `security-sast` | PR, main, weekly |
| OSV-Scanner | Apache-2.0 | Known vulnerabilities in dependencies | `security-sca` | PR, main, daily |
| Trivy | Apache-2.0 | The API image: system and Python packages | `security-container` | PR, main, daily |
| Checkov | Apache-2.0 | Terraform, Dockerfile, workflows | `security-iac` | PR, main, weekly |
| Zizmor, Actionlint | MIT | The workflows themselves | `security-cicd` | PR, main, weekly |
| Syft | Apache-2.0 | Lists of components (SBOM) | `security-sbom`, `backend-container` | Release, weekly, each image |
| Cosign | Apache-2.0 | Sign and verify the image | `backend-container`, `deploy-railway` | Each image, each deploy |
| OWASP ZAP | Apache-2.0 | The running web app | `security-dast` | Weekly, by hand |
| Prowler | Apache-2.0 | The AWS account | `security-cloud` | Weekly, once set up |
| Renovate | AGPL-3.0 | Dependency update pull requests | `renovate` | Daily, once set up |
| Falco | Apache-2.0 | Suspicious activity on a server | none | Installed by hand |

Three licence points: Gitleaks' ready-made GitHub Action is proprietary, so we run the MIT program itself. Semgrep's rules may be used internally but not redistributed, so they are downloaded for each scan and never stored here. Renovate's AGPL doesn't affect our code, because we only run it.

## Where tools run

- **A. GitHub Actions, no server:** everything except Falco.
- **B. On the application server:** Falco. Only for a server we control: it can't run on Railway or Vercel.
- **C. A separate permanent server:** only Dependency-Track (Apache-2.0), a website that collects SBOMs over time. Not installed, because the daily scans already cover one product. Consider it with several products or on-prem customers; it needs its own server with several GB of memory, a PostgreSQL database with backups, and HTTPS with its own user accounts.

## Design choices

- **One gate for all scanners.** They all produce SARIF (ZAP has its own JSON), so severity, thresholds and exceptions work the same everywhere.
- **Public logs show counts only.** The repository is public, so details go to code scanning, which needs write access. The comment on a pull request describes only the problems which that pull request adds, never the value of a secret. Older problems appear as numbers.
- **Scanners see tracked files only,** never an ignored `.env`. Most run without network access, and all without the Docker socket.
- **Everything is pinned** by digest or commit SHA, and the workflows get the fewest rights that work.
- **`[skip ci]` skips these checks too** on pushes and pull requests. The scheduled scans still run.
