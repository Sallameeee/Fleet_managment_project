"""Past working days of the demo transport company, driven by the real engine. usage: transport_demo_history.py [days]"""
import sys
from tr_lib import *
import transport_sim as sim, transport_core as tc
from datetime import timedelta
import warnings; warnings.filterwarnings("ignore")
if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else sim.HISTORY_DAYS
    t = time.time()
    def say(d, rows, trips): print(d, rows, "trips planned", trips, "driven", round(time.time() - t), "s", flush=True)
    sim.fill_history(ORG, n, say=say)
