"""Run SQL against the production Supabase Postgres (owner-approved operations only).

Credential: DATABASE_URL in .secrets/db.env (gitignored). It is never printed;
errors are scrubbed of it.

Usage:
  python -I qa/db.py -c "select 1"                  # read query, prints rows
  python -I qa/db.py --file fleet-management/migrations/048_trip_events.sql
                                                     # applies the file in ONE transaction
  python -I qa/db.py --file x.sql --dry-run          # runs it, then ROLLBACK
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET = ROOT / ".secrets" / "db.env"


def database_url() -> str:
    if not SECRET.exists():
        sys.exit(f"missing {SECRET} (copy db.env.example and paste DATABASE_URL)")
    for line in SECRET.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("DATABASE_URL="):
            url = line.split("=", 1)[1].strip().strip('"').strip("'")
            if url:
                return url
    sys.exit(f"DATABASE_URL is empty in {SECRET}")


def scrub(msg: str, url: str) -> str:
    msg = msg.replace(url, "<DATABASE_URL>")
    return re.sub(r"postgres(ql)?://[^\s'\"]+", "<DATABASE_URL>", msg)


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("-c", "--command")
    g.add_argument("--file")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    import psycopg

    url = database_url()
    sql = args.command if args.command else Path(args.file).read_text(encoding="utf-8")
    try:
        with psycopg.connect(url, connect_timeout=15, autocommit=False, gssencmode="disable", sslmode="require") as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                # A file can hold many statements: print every result set.
                while True:
                    if cur.description:
                        print("\t".join(d.name for d in cur.description))
                        for r in cur.fetchall():
                            print("\t".join("" if v is None else str(v) for v in r))
                    if not cur.nextset():
                        break
            if args.dry_run:
                conn.rollback()
                print("-- dry run: rolled back")
            else:
                conn.commit()
                if args.file:
                    print(f"-- applied {args.file} (committed)")
    except Exception as e:  # noqa: BLE001
        print("ERROR:", scrub(f"{type(e).__name__}: {e}", url), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
