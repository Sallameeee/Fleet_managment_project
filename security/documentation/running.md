# Running scans yourself

You need Docker, git and Python 3.11 or newer. The first run of each tool downloads its image.

```bash
security/scripts/scan.sh gitleaks      # secrets, full git history
security/scripts/scan.sh semgrep       # source code
security/scripts/scan.sh osv           # dependencies
security/scripts/scan.sh checkov       # Terraform, Dockerfile, workflows
security/scripts/scan.sh zizmor        # workflow security
security/scripts/scan.sh actionlint    # workflow mistakes

docker build -t routemind-api:scan fleet-management
security/scripts/scan.sh trivy routemind-api:scan

security/scripts/zap.sh local          # passive web test, closed network, dummy settings
security/scripts/zap.sh local --active # the same with attack requests

security/scripts/sbom.sh image routemind-api:scan backend
security/scripts/sbom.sh source fleet-dashboard dashboard
security/scripts/verify-image.sh <dockerhub-user>/fleet-management-backend:latest <owner>/<repo>

python3 -m unittest discover -s security/scripts   # tests of the gate
```

Put `DETAILS=1` in front of `scan.sh` or `zap.sh` to list each finding. Full reports are in `security/reports/`, which git ignores.

`zap.sh local` uses dummy settings, so it can't sign in. It tests pages and API replies for a visitor without an account, not what a signed-in user can reach.

| Exit code | Meaning |
|---|---|
| 0 | Passed, or report mode |
| 1 | Blocked by the policy |
| 2 | The scan, policy or an exception is broken. Never treat this as a pass. |
