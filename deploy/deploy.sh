#!/usr/bin/env bash
# Runs ON the app host (sent by .github/workflows/deploy-staging.yml through SSM).
#
#   deploy.sh <ssm-prefix> <image-tag>      e.g. deploy.sh /routemind/staging staging
#
# 1. Builds .env from every Parameter Store value under <ssm-prefix>/ (secrets stay
#    in AWS, encrypted; the file is chmod 600 and never leaves the host).
# 2. Logs in to Docker Hub (DOCKERHUB_USERNAME / DOCKERHUB_TOKEN under the prefix).
# 3. Pulls the images, applies database migrations, restarts, waits for health.
# A failure at any step stops the deploy and leaves the running version alone
# (migrations run before the restart, each in its own transaction).
set -euo pipefail

PREFIX="${1:?usage: deploy.sh <ssm-prefix> <image-tag>}"
TAG="${2:?usage: deploy.sh <ssm-prefix> <image-tag>}"
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
export HOME="${HOME:-/root}"   # SSM runs commands as root without HOME

TOKEN=$(curl -sf -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
REGION=$(curl -sf -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/placement/region)
export AWS_DEFAULT_REGION="$REGION"

echo "==> Reading settings from Parameter Store ($PREFIX/)"
aws ssm get-parameters-by-path --path "$PREFIX/" --recursive --with-decryption --output json \
  | python3 "$DIR/params_to_env.py" "$PREFIX" "$TAG" > .env.new
chmod 600 .env.new
mv .env.new .env

echo "==> Logging in to Docker Hub"
param() { aws ssm get-parameter --name "$PREFIX/$1" --with-decryption --query Parameter.Value --output text; }
param DOCKERHUB_TOKEN | docker login --username "$(param DOCKERHUB_USERNAME)" --password-stdin

echo "==> Pulling images (tag $TAG)"
docker compose pull --quiet

if grep -q '^DATABASE_URL=' .env; then
  echo "==> Applying database migrations"
  docker compose --profile migrate run --rm migrate
else
  echo "==> DATABASE_URL not set: skipping migrations"
fi

echo "==> Starting the new version"
docker compose up -d --remove-orphans --wait --wait-timeout 180

echo "==> Running version"
docker compose exec -T api python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/', timeout=5).read().decode())"
docker image prune -f >/dev/null
echo "==> Deployed $TAG"
