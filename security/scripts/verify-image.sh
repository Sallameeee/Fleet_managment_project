#!/usr/bin/env bash
# Check that an image was signed by this repository's own build on main.
#
#   verify-image.sh <image[:tag|@digest]> <owner/repo>
#
# Keyless Cosign: there is no key to keep. The signature proves that the named
# GitHub workflow, on the main branch, built exactly this image. Prints the
# verified name@digest. Uses `cosign` when installed, otherwise its container.
set -euo pipefail
IMAGE="${1:?usage: verify-image.sh <image> <owner/repo>}"
REPO="${2:?usage: verify-image.sh <image> <owner/repo>}"
# shellcheck source=../tools.env
source "$(cd "$(dirname "$0")" && pwd)/../tools.env"

cosign_cmd() {
  if command -v cosign >/dev/null; then
    cosign "$@"
  else
    docker run --rm "$COSIGN_IMAGE" "$@"
  fi
}

result="$(cosign_cmd verify "$IMAGE" --output json \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity "https://github.com/$REPO/.github/workflows/backend-container.yml@refs/heads/main")"
name="${IMAGE%@*}"
if [[ "${name##*/}" == *:* ]]; then name="${name%:*}"; fi
digest="$(python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["critical"]["image"]["docker-manifest-digest"])' <<<"$result")"
echo "$name@$digest"
