# Setup

The scans on pull requests, and of `main` on a schedule, work without any setup. A merge starts no second scan. Schedules and the "Run workflow" button appear once these files are on `main`. The steps below switch on the rest. They need an administrator of the GitHub repository.

## 1. Make the checks count

1. **Code scanning:** nothing to install. After the first scheduled scan, the findings of `main` are under Security → Code scanning.
2. **Protect `main`** (Settings → Rules → Rulesets): require a pull request and block force pushes.
3. **Clear or accept the findings** that fail the checks. Each run's summary shows how many are left.
4. **Enforcement is on:** `mode = "enforce"` in `security/policy.toml`. To let one tool only report for a while, add `mode = "report"` under its section, such as `[tools.trivy]`.
5. **Require the checks** in the same ruleset. Until then, a red check is a warning: it stops neither a merge nor a deployment. Start with `Security report`, which is red only for problems that the pull request itself adds. Add the separate scans, such as `gitleaks / gitleaks`, once their old findings are cleared.

## 2. Signed images

Signing starts with the first backend build on `main`. Until then, the "verify-image" job in the deploy workflow shows a failure that doesn't stop the deployment.

After a deployment where both "Sign the image and its SBOM" and "verify-image" succeed, add the repository **variable** `SIGNING_ENFORCE` = `true`. From then on, an image without a valid signature isn't deployed. To undo it in an emergency, delete the variable.

## 3. Renovate, without a GitHub App

1. Create a fine-grained personal access token for this repository only. Read and write: Contents, Pull requests, Issues, Workflows, Commit statuses. Read: Dependabot alerts. Give it an expiry date. The repository belongs to a personal account, so its owner has to create the token.
2. Save it as the repository **secret** `RENOVATE_TOKEN`.
3. Actions → Dependency updates (Renovate) → Run workflow.

It opens pull requests and never merges them.

## 4. Staging, when there is a URL

Add the repository variable `STAGING_URL`, and `STAGING_API_URL` if the API has its own address. The weekly passive scan then includes it. Also add each production domain to `security/zap/production-hosts.txt`.

## 5. AWS account

Follow [prowler/README.md](../prowler/README.md).
