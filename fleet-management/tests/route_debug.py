"""Debug one scenario in route mode: every accepted fix with the matcher state
and the decisions it produced.  python tests/route_debug.py G3 [--all]"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import gps_filter as gf  # noqa: E402
import scenarios as S  # noqa: E402
import stop_progress as sp  # noqa: E402


def main():
    sid = sys.argv[1]
    sc = next(s for s in S.SCENARIOS if s["id"] == sid)
    if "--seed" in sys.argv:
        sc = dict(sc, seed=int(sys.argv[sys.argv.index("--seed") + 1]))
    stops, fixes = S.build(sc)
    cfg = sp.config(sc.get("cfg"))
    route = S.route_for(sc, stops, cfg)
    print("route", route["quality"], round(route["length_m"]), {k: (round(v["along"]), round(v["offset"])) for k, v in route["stops"].items()})
    acc, _ = gf.filter_fixes(fixes)
    st = sp.new_state()
    for f in acc:
        st, ds = sp.step(st, stops, f, cfg, route)
        rm = st.get("rm") or {}
        show = "--all" in sys.argv or ds
        if show:
            a = rm.get("a")
            print(f"{f['recorded_at'][11:19]} sp={f.get('speed')} k={st['k']} a={None if a is None else round(a)} off={None if rm.get('off') is None else round(rm['off'])} "
                  f"on={rm.get('on')} head={rm.get('head')} back={round(rm.get('back_m') or 0)} ww={rm.get('ww')} inside={st.get('inside')}")
            for d in ds:
                if d["type"] != "visit":
                    print("     ", d["type"], d.get("stop_id"), d["message"][:120])
    st, ds = sp.finalize(st, stops, fixes[-1]["recorded_at"], cfg)
    for d in ds:
        if d["type"] != "visit":
            print("  END", d["type"], d.get("stop_id"), d["message"][:120])


if __name__ == "__main__":
    main()
