# Deploying RouteMind (staging on AWS)

The same two images and this folder run every environment: the `staging` EC2 host today, production next, on-prem customers in milestone 3.

```
git push staging ─► CI builds + tests + scans each image ─► Docker Hub :staging
                 └► deploy-staging.yml ─(OIDC)─► S3 bundle + SSM ─► deploy.sh on the host
deploy.sh: Parameter Store ─► .env ─► docker compose pull ─► migrate.py ─► up --wait
```

| File | What it does |
|---|---|
| `docker-compose.yml` | Caddy (80/443) → dashboard (`/`) and API (`/api`), plus a one-shot `migrate` job |
| `Caddyfile` | HTTPS when `SITE_ADDRESS` is a domain, plain HTTP on `:80` when it is empty |
| `deploy.sh` | Runs on the host: settings from Parameter Store, Docker Hub login, pull, migrate, restart, health |
| `params_to_env.py` | Used by `deploy.sh` to write `.env` safely (quotes, `$`) |
| `put-params.sh` | Run on your machine: copies a local env file into Parameter Store, encrypted |
| `.env.example` | Every setting the containers read |

## First-time setup (in this order)

1. **State bucket** (once per AWS account)
   ```
   cd Infrastructure/bootstrap && terraform init && terraform apply -var aws_region=eu-north-1
   ```
2. **Move Terraform state to S3**
   ```
   cd Infrastructure
   cp backend.hcl.example backend.hcl        # put the bucket name from step 1
   terraform init -backend-config=backend.hcl -migrate-state
   terraform plan                              # read it, then:
   terraform apply
   ```
3. **Settings into Parameter Store.** Copy `deploy/.env.example` to a file outside the repo (e.g. `~/routemind-staging.env`), fill it in, then:
   ```
   deploy/put-params.sh "$(terraform -chdir=Infrastructure output -raw ssm_prefix)" ~/routemind-staging.env
   ```
   Required: `DASHBOARD_IMAGE`, `API_IMAGE`, `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN` (a read-only Docker Hub access token), the three `SUPABASE_*`, `IMPERSONATION_SECRET`. Add `DATABASE_URL` to let deploys apply migrations.
4. **GitHub repository variables.** Copy the values from `terraform output github_actions_variables` into Settings → Secrets and variables → Actions → **Variables**.
5. **Record the migrations already applied by hand** (once per existing database, before the first deploy with `DATABASE_URL` set):
   ```
   docker run --rm -e DATABASE_URL='postgresql://...' <api-image> python migrate.py --status
   docker run --rm -e DATABASE_URL='postgresql://...' <api-image> python migrate.py --baseline 067
   ```
   Use the number of the last file you really pasted into the SQL editor. Until this is done, `migrate.py` refuses to run on that database, so it can't apply anything twice.
6. **Deploy**: push to `staging`, or Actions → *Deploy staging to AWS* → Run workflow on `staging`.
7. **Check** `terraform output app_url`, and `/api/` shows `version` and `commit`.

## Day to day

- **Change a setting:** run `put-params.sh` again, then redeploy (step 6).
- **Shell on the host:** `aws ssm start-session --target <instance_id>`. SSH isn't needed. Remove `ssh_cidrs` / `key_name` from `terraform.tfvars` once Session Manager works.
- **Logs:** CloudWatch Logs, group `terraform output log_group`, one stream per container.
- **Release a version:** `git tag v1.0.0 && git push origin v1.0.0` publishes images tagged `1.0.0`.

## When you get a domain

Point an A record at `terraform output public_ip`, then set `SITE_ADDRESS=fleet.example.com`, `DASHBOARD_URL=https://fleet.example.com` and `NEXT_PUBLIC_DASHBOARD_URL` (same URL) with `put-params.sh`, and redeploy. Caddy gets the HTTPS certificate by itself. Mobile apps then use `https://fleet.example.com/api`.
