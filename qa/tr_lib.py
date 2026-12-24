"""Local helper: the backend in this process, acting as a user of the demo transport company."""
import os, sys, json, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; BE = ROOT / "fleet-management"
sys.path[:0] = [str(BE), str(BE / "demo_data")]; os.chdir(BE); os.environ["LIFECYCLE_SWEEP"] = "0"
for l in (ROOT / "fleet-dashboard" / ".env.local").read_text(encoding="utf8").splitlines():
    if l.startswith("NEXT_PUBLIC_MAPBOX_TOKEN="): os.environ.setdefault("MAPBOX_TOKEN", l.split("=", 1)[1].strip().strip('"'))
import alert_delivery; alert_delivery.start = lambda *a, **k: None
import main
import logging; logging.getLogger("httpx").setLevel(logging.WARNING)
from auth import mint_impersonation_token
from database import supabase
from fastapi.testclient import TestClient
api = TestClient(main.app)
ORG = supabase.table("organizations").select("id").eq("slug", "nawras-demo").limit(1).execute().data[0]["id"]
def head(role="dispatcher"):
    o = supabase.table("profiles").select("id").eq("org_id", ORG).eq("role", role).limit(1).execute().data[0]["id"]
    return {"Authorization": "Bearer " + mint_impersonation_token(o, ORG, o)["token"]}
H = head()
def call(m, path, body=None, h=None, ok=True):
    t = time.time(); r = api.request(m, "/transport" + path, headers=h or H, **({"json": body} if body is not None else {}))
    ms = round((time.time() - t) * 1000)
    if ok and r.status_code >= 300: print("!!", m, path, r.status_code, r.text[:400])
    try: return r.json(), ms, r.status_code
    except Exception: return r.content, ms, r.status_code
