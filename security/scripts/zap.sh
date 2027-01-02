#!/usr/bin/env bash
# OWASP ZAP web security tests.
#
#   zap.sh local             passive scan of this code, started in throwaway containers
#   zap.sh local --active    the same with attack requests (still only the containers)
#   zap.sh staging           passive scan of $STAGING_URL (and $STAGING_API_URL if set)
#   zap.sh staging --active  attack requests; needs CONFIRM_HOST=<the staging host>
#
# "local" runs on a Docker network without internet access and with dummy
# settings, so no real database, user or service can be touched.
# Hosts in security/zap/production-hosts.txt are always refused.
set -euo pipefail

MODE="${1:?usage: zap.sh local|staging [--active]}"
ACTIVE="${2:-}"
[[ "$ACTIVE" == "" || "$ACTIVE" == "--active" ]] || { echo "Unknown option: $ACTIVE" >&2; exit 2; }
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
# shellcheck source=../tools.env
source security/tools.env
# shellcheck source=lib.sh
source security/scripts/lib.sh
OUT="${REPORT_DIR:-security/reports}"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
NET="routemind-zap-$$"

cleanup() {
  docker rm --force "$NET-api" "$NET-dashboard" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

check_target() {
  python3 - "$1" security/zap/production-hosts.txt <<'PY'
import sys, urllib.parse
url = urllib.parse.urlsplit(sys.argv[1])
host = (url.hostname or "").rstrip(".").lower()
if url.scheme not in ("http", "https") or not host:
    sys.exit("Not a web address")
for line in open(sys.argv[2], encoding="utf-8"):
    name = line.split("#")[0].strip().lower()
    if name and (host == name or host.endswith("." + name)):
        sys.exit("Refused: this is a production host")
print(host)
PY
}

# zap <report-name> <network> <zap script> [arguments...]
zap() {
  local name="$1" network="$2" rc=0
  shift 2
  mkdir -p "$WORK/$name"
  chmod 755 "$WORK"
  chmod 777 "$WORK/$name"   # ZAP's own user writes here
  docker run --rm --network "$network" --cap-drop ALL --security-opt no-new-privileges \
    --volume "$WORK/$name:/zap/wrk" "$ZAP_IMAGE" \
    "$@" -I -J report.json -r report.html >"$WORK/$name.log" 2>&1 || rc=$?
  # 0 clean, 1 and 2 findings, anything else: ZAP itself failed.
  if ((rc > 2)) || [[ ! -s "$WORK/$name/report.json" ]]; then
    tail -n 30 "$WORK/$name.log" >&2
    echo "ZAP could not finish the $name scan (exit $rc)" >&2
    exit 2
  fi
  cp "$WORK/$name/report.json" "$OUT/zap-$name.json"
  cp "$WORK/$name/report.html" "$OUT/zap-$name.html"
  echo "== $name"
  local args=()
  if [[ "${DETAILS:-0}" == 1 ]]; then args+=(--details); fi
  python3 security/scripts/gate.py scan zap "$OUT/zap-$name.json" "${args[@]}" || RESULT=$?
}

wait_for() {
  for _ in $(seq 60); do
    if docker run --rm --network "$NET" --entrypoint curl "$ZAP_IMAGE" --fail --silent --output /dev/null "$1"; then return; fi
    sleep 2
  done
  echo "$1 did not start" >&2
  docker logs --tail 20 "$2" >&2
  exit 2
}

web=zap-baseline.py
api=(-S)   # safe mode: no attack requests
if [[ -n "$ACTIVE" ]]; then web=zap-full-scan.py; api=(); fi
RESULT=0

case "$MODE" in
  local)
    mkdir "$WORK/src"
    copy_sources "$WORK/src" fleet-management
    copy_sources "$WORK/src" fleet-dashboard
    docker build --quiet --tag routemind-api:zap "$WORK/src/fleet-management"
    docker build --quiet --tag routemind-dashboard:zap --file security/zap/dashboard.Dockerfile "$WORK/src/fleet-dashboard"
    docker network create --internal "$NET" >/dev/null
    docker run --detach --name "$NET-api" --network "$NET" --network-alias api --memory 1g \
      --env SUPABASE_URL=http://127.0.0.1:9 --env SUPABASE_SERVICE_KEY=scan-only \
      --env SUPABASE_ANON_KEY=scan-only --env IMPERSONATION_SECRET=scan-only-not-a-real-secret-value \
      --env LIFECYCLE_SWEEP=0 routemind-api:zap >/dev/null
    docker run --detach --name "$NET-dashboard" --network "$NET" --network-alias dashboard --memory 1g \
      routemind-dashboard:zap >/dev/null
    wait_for http://api:8080/ "$NET-api"
    wait_for http://dashboard:3000/login "$NET-dashboard"
    zap dashboard "$NET" "$web" -t http://dashboard:3000/login -m 2 -T 10
    zap api "$NET" zap-api-scan.py -t http://api:8080/openapi.json -f openapi -T 10 "${api[@]}"
    ;;
  staging)
    : "${STAGING_URL:?set STAGING_URL to the staging address}"
    for url in "$STAGING_URL" ${STAGING_API_URL:+"$STAGING_API_URL"}; do
      host="$(check_target "$url")"
      if [[ -n "$ACTIVE" && " ${CONFIRM_HOST:-} " != *" $host "* ]]; then
        echo "An active scan sends attack requests. Set CONFIRM_HOST to the staging host to go on." >&2
        exit 2
      fi
    done
    zap dashboard bridge "$web" -t "$STAGING_URL" -m 2 -T 10
    if [[ -n "${STAGING_API_URL:-}" ]]; then
      zap api bridge zap-api-scan.py -t "${STAGING_API_URL%/}/openapi.json" -f openapi -T 10 "${api[@]}"
    fi
    ;;
  *) echo "Unknown mode: $MODE" >&2; exit 2 ;;
esac
exit "$RESULT"
