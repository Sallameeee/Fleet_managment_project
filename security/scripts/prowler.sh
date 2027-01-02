#!/usr/bin/env bash
# Prowler: read-only security check of the AWS account you're signed in to.
#
#   AWS_REGION=eu-north-1 security/scripts/prowler.sh
#
# Credentials come from the environment (AWS_ACCESS_KEY_ID and so on). Use a
# role with only SecurityAudit and ViewOnlyAccess. Prints counts and applies
# security/policy.toml; DETAILS=1 lists each finding. The full
# report goes to $REPORT_DIR (security/reports) and describes real weaknesses,
# so don't publish it.
set -euo pipefail
: "${AWS_REGION:?set AWS_REGION}"
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
# shellcheck source=../tools.env
source security/tools.env
OUT="${REPORT_DIR:-security/reports}"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
chmod 755 "$WORK"
mkdir "$WORK/out"
chmod 777 "$WORK/out"   # Prowler's own user writes here

rc=0
docker run --rm --env AWS_ACCESS_KEY_ID --env AWS_SECRET_ACCESS_KEY --env AWS_SESSION_TOKEN \
  --volume "$WORK/out:/out" "$PROWLER_IMAGE" aws --region "$AWS_REGION" \
  --output-formats json-ocsf html --output-directory /out --output-filename prowler \
  --no-banner >"$WORK/prowler.log" 2>&1 || rc=$?
# 0 = clean, 3 = some checks failed. Anything else: Prowler itself failed.
if [[ "$rc" != 0 && "$rc" != 3 ]] || [[ ! -s "$WORK/out/prowler.ocsf.json" ]]; then
  echo "Prowler could not finish (exit $rc). Run it locally to see why." >&2
  exit 2
fi
cp "$WORK"/out/prowler.* "$OUT/"
args=()
if [[ "${DETAILS:-0}" == 1 ]]; then args+=(--details); fi
python3 security/scripts/gate.py scan prowler "$OUT/prowler.ocsf.json" "${args[@]}"
