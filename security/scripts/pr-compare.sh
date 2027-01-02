#!/usr/bin/env bash
# Which problems does this branch add? Run scan.sh <tool> first.
#
#   security/scripts/pr-compare.sh <tool>
#
# Scans the base commit with the same scanner and settings, and writes the
# difference to security/reports/pr/<tool>.json. BASE is the commit to compare
# with; the default fits the merge commit that GitHub checks out for a PR.
set -euo pipefail
TOOL="${1:?usage: pr-compare.sh <tool>}"
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
BASE="$(git rev-parse --verify "${BASE:-HEAD^1}^{commit}")"
REPORTS="$PWD/security/reports"
mkdir -p "$REPORTS/pr"
rm -f "$REPORTS/pr/$TOOL.json"

args=()
if [[ "$TOOL" != gitleaks ]]; then   # gitleaks names the commit of each finding
  WORK="$(mktemp -d)"
  trap 'git worktree remove --force "$WORK/tree" 2>/dev/null; rm -rf "$WORK"' EXIT
  git worktree add --quiet --detach "$WORK/tree" "$BASE"
  image=()
  if [[ "$TOOL" == trivy ]]; then
    docker build --quiet --tag routemind-api:base "$WORK/tree/fleet-management" >/dev/null
    image=(routemind-api:base)
  fi
  SOURCE_ROOT="$WORK/tree" REPORT_DIR="$WORK/report" SCAN_ONLY=1 \
    security/scripts/scan.sh "$TOOL" "${image[@]}"
  args=(--base-report "$WORK/report/$TOOL.sarif")
fi
python3 security/scripts/pr_report.py compare "$TOOL" "$REPORTS/$TOOL.sarif" \
  --base "$BASE" --out "$REPORTS/pr/$TOOL.json" "${args[@]}"
