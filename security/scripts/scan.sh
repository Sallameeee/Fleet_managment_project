#!/usr/bin/env bash
# Run one scanner exactly as CI does. Needs Docker, git and Python 3.11+.
#
#   security/scripts/scan.sh gitleaks|semgrep|osv|checkov|zizmor|actionlint
#   security/scripts/scan.sh trivy <local-image>
#
# DETAILS=1 lists each finding. Reports are written to $REPORT_DIR
# (default: security/reports, which git ignores).
#
# Scanners get a copy of the files git knows about, never ignored files, so a
# local .env is not read.
set -euo pipefail

TOOL="${1:?usage: scan.sh <tool> [image]}"
ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
cd "$ROOT"
# shellcheck source=../tools.env
source security/tools.env
# shellcheck source=lib.sh
source security/scripts/lib.sh
OUT="${REPORT_DIR:-$ROOT/security/reports}"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
SARIF="$OUT/$TOOL.sarif"
rm -f "$SARIF"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
SRC="$WORK/src"
mkdir -p "$SRC" "$WORK/out"

# Run as the calling user so reports are never owned by root.
run() {
  docker run --rm --user "$(id -u):$(id -g)" --env HOME=/tmp \
    --cap-drop ALL --security-opt no-new-privileges \
    --volume "$SRC:/src:ro" --volume "$WORK/out:/out" --workdir /src "$@"
}

# Exit codes that mean "findings" are fine; anything else is a failed scan.
allow() {
  local ok="$1" rc=0
  shift
  "$@" || rc=$?
  [[ " $ok " == *" $rc "* ]] || { echo "$TOOL failed (exit $rc)" >&2; exit 2; }
}

case "$TOOL" in
  gitleaks)
    # The full history, every branch that was fetched. Values are never printed.
    git_dir="$(git rev-parse --path-format=absolute --git-common-dir)"
    cp security/gitleaks/gitleaks.toml "$SRC/"
    if [[ -f .gitleaksignore ]]; then cp .gitleaksignore "$SRC/"; fi
    allow 0 run --network none --volume "$git_dir:/repo/.git:ro" \
      --env GIT_CONFIG_COUNT=1 --env GIT_CONFIG_KEY_0=safe.directory --env GIT_CONFIG_VALUE_0='*' \
      "$GITLEAKS_IMAGE" git /repo --config /src/gitleaks.toml --gitleaks-ignore-path /src \
      --log-opts=--all --redact=100 --no-banner --exit-code 0 \
      --report-format sarif --report-path /out/r.sarif
    ;;
  semgrep)
    copy_sources "$SRC"
    configs=(--config security/semgrep/rules)
    while read -r set; do configs+=(--config "$set"); done < <(grep -Ev '^\s*(#|$)' security/semgrep/rulesets.txt)
    allow 0 run "$SEMGREP_IMAGE" semgrep scan --metrics=off --disable-version-check --quiet \
      --jobs 2 --exclude security/semgrep/rules "${configs[@]}" --sarif-output=/out/r.sarif . >/dev/null
    ;;
  osv)
    copy_sources "$SRC"
    allow "0 1" run "$OSV_IMAGE" scan source --recursive --config security/osv/osv-scanner.toml \
      --format sarif --output-file /out/r.sarif /src
    ;;
  checkov)
    copy_sources "$SRC"
    allow "0 1" run --network none "$CHECKOV_IMAGE" --directory . \
      --config-file security/checkov/checkov.yaml --output sarif --output-file-path /out >/dev/null
    mv "$WORK/out/results_sarif.sarif" "$WORK/out/r.sarif"
    ;;
  zizmor)
    copy_sources "$SRC"
    allow 0 run --network none "$ZIZMOR_IMAGE" --offline --no-progress --format sarif . >"$WORK/out/r.sarif"
    ;;
  actionlint)
    copy_sources "$SRC"
    allow "0 1" run --network none "$ACTIONLINT_IMAGE" \
      -format "$(cat security/actionlint/sarif.tmpl)" .github/workflows/*.yml >"$WORK/out/r.sarif"
    ;;
  trivy)
    IMAGE="${2:?usage: scan.sh trivy <local-image>}"
    cp security/trivy/trivy.yaml "$SRC/"
    # A saved image, so the scanner never needs access to the Docker socket.
    docker save --output "$WORK/out/image.tar" "$IMAGE"
    allow 0 run "$TRIVY_IMAGE" image --config /src/trivy.yaml --quiet --cache-dir /tmp/trivy \
      --input /out/image.tar --format sarif --output /out/r.sarif
    ;;
  *)
    echo "Unknown tool: $TOOL" >&2
    exit 2
    ;;
esac

# Paths relative to the repository, as GitHub code scanning expects.
sed 's#file:///src/##g; s#"/src/#"#g' "$WORK/out/r.sarif" >"$SARIF"

args=()
if [[ "${DETAILS:-0}" == 1 ]]; then args+=(--details); fi
python3 security/scripts/gate.py scan "$TOOL" "$SARIF" "${args[@]}"
