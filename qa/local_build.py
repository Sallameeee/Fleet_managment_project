"""Makes sure the pages opened on this computer are made from the dashboard's code of now.

  fleet-management/venv/Scripts/python.exe qa/local_build.py [--check]

Called by qa/local_demo.bat. It builds fleet-dashboard/.next-local when there is no finished
build, or when the code changed since the last one. A build that fails puts the pages that were
there before back and says so (exit 3); with no pages at all it exits with 1.
"""
import hashlib, os, shutil, subprocess, sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "fleet-dashboard"
OUT, OLD = WEB / ".next-local", WEB / ".next-local-old"
MARK = OUT / "made-from.txt"
API = "http://127.0.0.1:8000"
FOLDERS = ("app", "classic", "components", "lib", "views", "public", "styles")
FILES = ("package.json", "package-lock.json", "next.config.mjs", "tailwind.config.ts", "postcss.config.mjs", ".env.local")
REWRITTEN = ("tsconfig.json", "tsconfig.tsbuildinfo", "next-env.d.ts")       # by next itself, at every build


def code_now() -> str:
    """One line for everything the pages are made from, whatever the clock or git did to the dates."""
    h = hashlib.sha256(API.encode())
    for p in sorted([WEB / f for f in FILES] + [p for d in FOLDERS for p in (WEB / d).rglob("*")]):
        if p.is_file():
            h.update(p.relative_to(WEB).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def finished(at: Path) -> bool:
    return (at / "BUILD_ID").is_file() and (at / "prerender-manifest.json").is_file()


def main() -> int:
    if OLD.exists():                                      # a build that was cut in the middle
        if finished(OLD) and not (finished(OUT) and MARK.is_file()):
            shutil.rmtree(OUT, ignore_errors=True)
            OLD.rename(OUT)
        else:
            shutil.rmtree(OLD, ignore_errors=True)
    now = code_now()
    if finished(OUT) and MARK.is_file() and MARK.read_text().strip() == now:
        print("The pages are up to date.")
        return 0
    if "--check" in sys.argv:
        print("The pages are older than the code.")
        return 2
    print("The dashboard's code changed. Preparing the pages again, this takes a few minutes...", flush=True)
    try:
        if OUT.exists():
            OUT.rename(OLD)
    except OSError:
        print("The pages are open in another window. Close the two small RouteMind windows, then start again.")
        return 1
    if (OLD / "cache").is_dir():                           # makes the next build shorter
        OUT.mkdir()
        shutil.copytree(OLD / "cache", OUT / "cache")
    kept = {f: (WEB / f).read_bytes() for f in REWRITTEN if (WEB / f).is_file()}
    env = {**os.environ, "NEXT_DIST_DIR": ".next-local", "NEXT_PUBLIC_API_URL": API, "NEXT_TELEMETRY_DISABLED": "1",
           "NODE_OPTIONS": os.environ.get("NODE_OPTIONS") or "--max-old-space-size=1100"}
    try:
        code = subprocess.run("npx next build", shell=True, cwd=WEB, env=env).returncode
    finally:
        for f, was in kept.items():
            if (WEB / f).read_bytes() != was:
                (WEB / f).write_bytes(was)
    if code == 0 and finished(OUT):
        MARK.write_text(now)
        shutil.rmtree(OLD, ignore_errors=True)
        print("The pages are ready.")
        return 0
    shutil.rmtree(OUT, ignore_errors=True)
    print("The pages could not be prepared. Read the lines above.")
    if not finished(OLD):
        return 1
    OLD.rename(OUT)
    print("The pages that open now are the OLD ones, from before the last changes.")
    return 3


if __name__ == "__main__":
    sys.exit(main())
