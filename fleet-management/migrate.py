"""Apply the numbered SQL files in migrations/ to the database, once each.

Until now every file was pasted into the Supabase SQL editor by hand. On-prem
customers cannot do that, and neither should a deploy, so this runner keeps a
`schema_migrations` table and applies only what is missing, in number order.

    python migrate.py                  apply pending migrations
    python migrate.py --status         list applied / pending, change nothing
    python migrate.py --baseline 067   record 001..067 as applied WITHOUT running
                                       them (a database where they were already
                                       pasted in by hand: run this once)

Needs DATABASE_URL: a direct Postgres connection string. For Supabase cloud it is
Project Settings -> Database -> Connection string (session pooler, port 5432).

Safety:
  * Each file runs in its own transaction: a failing file changes nothing and
    stops the run, so later files never run on top of a half-applied one.
  * A Postgres advisory lock stops two deploys migrating at the same time.
  * On a database that already has our tables but no schema_migrations table,
    it refuses to run and asks for --baseline, instead of re-running 001..067
    on top of a live database.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
FILE_RE = re.compile(r"^(\d{3,})_[\w.-]+\.sql$")
LOCK_KEY = 815_200_431  # any constant; shared by every runner of this app

CREATE_TABLE = """
create table if not exists schema_migrations (
    version    text primary key,
    filename   text not null,
    applied_at timestamptz not null default now(),
    baseline   boolean not null default false
)
"""


def migration_files() -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    seen: dict[str, str] = {}
    for path in sorted(MIGRATIONS_DIR.iterdir()):
        m = FILE_RE.match(path.name)
        if not m:
            continue
        version = m.group(1)
        if version in seen:
            sys.exit(f"Two migrations share number {version}: {seen[version]} and {path.name}")
        seen[version] = path.name
        files.append((version, path))
    return sorted(files, key=lambda f: int(f[0]))


def has_table(cur: psycopg.Cursor, name: str) -> bool:
    cur.execute("select to_regclass(%s) is not null", (f"public.{name}",))
    return bool(cur.fetchone()[0])


def applied_versions(cur: psycopg.Cursor) -> set[str]:
    cur.execute("select version from schema_migrations")
    return {row[0] for row in cur.fetchall()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true", help="show applied and pending, change nothing")
    group.add_argument("--baseline", metavar="NNN", help="record migrations up to NNN as applied without running them")
    args = parser.parse_args()

    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL is not set: nothing to migrate.", file=sys.stderr)
        return 2

    files = migration_files()
    with psycopg.connect(url, autocommit=True) as conn:
        cur = conn.cursor()
        cur.execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
        try:
            tracked = has_table(cur, "schema_migrations")
            if args.status:
                done = applied_versions(cur) if tracked else set()
                for version, path in files:
                    print(f"{'applied' if version in done else 'PENDING'}  {path.name}")
                if not tracked:
                    print("\n(no schema_migrations table yet)")
                return 0

            if args.baseline:
                upto = int(args.baseline)
                cur.execute(CREATE_TABLE)
                n = 0
                for version, path in files:
                    if int(version) <= upto:
                        cur.execute(
                            "insert into schema_migrations (version, filename, baseline) values (%s, %s, true) "
                            "on conflict (version) do nothing",
                            (version, path.name),
                        )
                        n += cur.rowcount
                print(f"Baseline: recorded {n} migration(s) up to {args.baseline} as already applied.")
                return 0

            if not tracked and has_table(cur, "organizations"):
                print(
                    "This database already has RouteMind tables but no schema_migrations table.\n"
                    "Its migrations were applied by hand. Record them first, once:\n"
                    "    python migrate.py --baseline <last number already applied>\n"
                    "Refusing to run so nothing is applied twice.",
                    file=sys.stderr,
                )
                return 3

            cur.execute(CREATE_TABLE)
            done = applied_versions(cur)
            pending = [(v, p) for v, p in files if v not in done]
            if not pending:
                print("Database is up to date.")
                return 0
            for version, path in pending:
                print(f"Applying {path.name} ...", flush=True)
                sql = path.read_text(encoding="utf-8")
                try:
                    with conn.transaction():
                        cur.execute(sql)
                        cur.execute(
                            "insert into schema_migrations (version, filename) values (%s, %s)",
                            (version, path.name),
                        )
                except psycopg.Error as exc:
                    print(f"FAILED in {path.name}: {exc}", file=sys.stderr)
                    print("Nothing from this file was kept. Fix it and run again.", file=sys.stderr)
                    return 1
            print(f"Applied {len(pending)} migration(s).")
            return 0
        finally:
            cur.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))


if __name__ == "__main__":
    sys.exit(main())
