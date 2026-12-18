#!/usr/bin/env bash
# Copy a local env file into Parameter Store, encrypted (SecureString).
# Run from YOUR machine, once per environment and whenever a value changes:
#
#   ./put-params.sh /routemind/staging staging.env
#
# staging.env uses the same KEY=value lines as .env.example (no quotes needed).
# Values are never written to Terraform state or to git.
set -euo pipefail
PREFIX="${1:?usage: put-params.sh <ssm-prefix> <env-file>}"
FILE="${2:?usage: put-params.sh <ssm-prefix> <env-file>}"

while IFS= read -r line || [[ -n "$line" ]]; do
  [[ -z "${line// }" || "$line" =~ ^[[:space:]]*# ]] && continue
  key="${line%%=*}"; value="${line#*=}"
  key="$(echo "$key" | xargs)"
  [[ -z "$value" ]] && { echo "skip  $key (empty)"; continue; }
  aws ssm put-parameter --name "$PREFIX/$key" --type SecureString --value "$value" --overwrite >/dev/null
  echo "saved $PREFIX/$key"
done < "$FILE"
