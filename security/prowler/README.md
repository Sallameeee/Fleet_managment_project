# Prowler: checking the AWS account

Prowler reads AWS settings and compares them with security standards. It changes nothing in the account.

1. Check whether the account already has a GitHub identity provider:
   ```bash
   aws iam list-open-id-connect-providers
   ```
   If `token.actions.githubusercontent.com` is listed, use `false` below.
2. Create the read-only role. Read the plan before you answer `yes`:
   ```bash
   cd security/prowler
   terraform init
   terraform apply -var aws_region=eu-north-1 -var github_repository=<owner>/<repo> -var create_github_oidc_provider=true
   ```
   State is stored in this folder, and git ignores it. Keep the file.
3. Add two repository **variables** in GitHub: `AWS_PROWLER_ROLE_ARN` (the `role_arn` output) and `AWS_REGION`.
4. Actions → Security: AWS account (Prowler) → Run workflow.

The role can be used only by workflows on `main`. If `Infrastructure/` later manages the identity provider too, only one of the two may create it.

While the repository is public, the workflow shows only counts, because anyone could download a report. For the details, sign in to AWS with a read-only role and run:

```bash
AWS_REGION=eu-north-1 security/scripts/prowler.sh
```
