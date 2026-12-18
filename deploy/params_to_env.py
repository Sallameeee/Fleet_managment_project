"""Turn `aws ssm get-parameters-by-path --output json` (stdin) into a .env file.

    params_to_env.py <prefix> <image-tag>

/routemind/staging/SUPABASE_URL -> SUPABASE_URL='...'. Docker Hub login values are
left out (deploy.sh uses them directly; the containers never need them).
"""

import json
import sys

SKIP = {"DOCKERHUB_USERNAME", "DOCKERHUB_TOKEN"}

prefix, tag = sys.argv[1].rstrip("/") + "/", sys.argv[2]
params = json.load(sys.stdin)["Parameters"]
out = {}
for p in params:
    name = p["Name"][len(prefix):] if p["Name"].startswith(prefix) else p["Name"].rsplit("/", 1)[-1]
    if "/" in name or name in SKIP:
        continue
    value = p["Value"]
    if "\n" in value:
        sys.exit(f"{name}: multi-line values are not supported; store it on one line (e.g. minified JSON)")
    out[name] = value
out["IMAGE_TAG"] = tag

for name in sorted(out):
    value = out[name]
    # Single quotes: Compose reads the value literally (no $ expansion, no escapes).
    if "'" in value:
        value = '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "$$") + '"'
    else:
        value = f"'{value}'"
    print(f"{name}={value}")
