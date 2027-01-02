#!/usr/bin/env bash
# Software inventories (SBOMs) made by Syft, in CycloneDX and SPDX.
#
#   sbom.sh image <local-image> <name>     e.g. routemind-api:scan backend
#   sbom.sh source <folder> <name>         e.g. fleet-dashboard dashboard
#
# Writes <name>.cdx.json and <name>.spdx.json to $REPORT_DIR (security/reports).
set -euo pipefail
KIND="${1:?usage: sbom.sh image|source <target> <name>}"
TARGET="${2:?missing target}"
NAME="${3:?missing name}"
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
# shellcheck source=../tools.env
source security/tools.env
# shellcheck source=lib.sh
source security/scripts/lib.sh
OUT="${REPORT_DIR:-security/reports}"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir "$WORK/in" "$WORK/out"

case "$KIND" in
  image) docker save --output "$WORK/in/image.tar" "$TARGET"; from="docker-archive:/in/image.tar" ;;
  source) copy_sources "$WORK/in" "$TARGET"; from="dir:/in/$TARGET" ;;
  *) echo "Unknown kind: $KIND" >&2; exit 2 ;;
esac

docker run --rm --network none --user "$(id -u):$(id -g)" --cap-drop ALL \
  --security-opt no-new-privileges --env SYFT_CHECK_FOR_APP_UPDATE=false --env HOME=/tmp \
  --tmpfs /tmp:mode=1777 --volume "$WORK/in:/in:ro" --volume "$WORK/out:/out" \
  "$SYFT_IMAGE" scan "$from" --quiet --source-name "$NAME" \
  --output "cyclonedx-json=/out/$NAME.cdx.json" --output "spdx-json=/out/$NAME.spdx.json"
cp "$WORK/out/$NAME".*.json "$OUT/"
python3 - "$OUT/$NAME.cdx.json" <<'PY'
import json, sys
n = len(json.load(open(sys.argv[1], encoding="utf-8")).get("components", []))
print(f"{sys.argv[1]}: {n} components")
sys.exit(0 if n else "The inventory is empty")
PY
