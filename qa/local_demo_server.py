"""The backend on this machine, for showing the product when the hosted server is not available.

Started by qa/local_demo.bat. Same code, same database. It refuses to start while the hosted
server answers: the simulated day must be driven by one server only. Nobody is notified from here.
"""
import json, os, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE = "https://fleetmanagmentproject-production-1bd7d791.up.railway.app/"
try:
    if "commit" in json.loads(urllib.request.urlopen(LIVE, timeout=15).read()):
        print("The hosted server is running. Use the website instead: https://fleet-managment-project.vercel.app")
        sys.exit(3)
except SystemExit:
    raise
except Exception:
    pass

os.environ["LIFECYCLE_SWEEP"] = "0"          # the other modules' background jobs stay off
BE = ROOT / "fleet-management"
for line in (ROOT / "fleet-dashboard" / ".env.local").read_text(encoding="utf8").splitlines():
    if line.startswith("NEXT_PUBLIC_MAPBOX_TOKEN="):
        os.environ.setdefault("MAPBOX_TOKEN", line.split("=", 1)[1].strip().strip('"'))
sys.path[:0] = [str(BE), str(BE / "demo_data")]
os.chdir(BE)
import alert_delivery
alert_delivery.start = lambda *a, **k: None  # no notices to anyone
import main
import transport_engine, transport_sim
import uvicorn

os.environ["LIFECYCLE_SWEEP"] = "1"
transport_engine.start_worker()
transport_sim.start_worker()
os.environ["LIFECYCLE_SWEEP"] = "0"
uvicorn.run(main.app, host="127.0.0.1", port=8000, log_level="warning")
