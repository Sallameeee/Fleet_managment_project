# Phone readiness + in-app updates + release signing — progress log

Started 2026-11-29 ~16:00 UTC. Branches: `feat/readiness-and-updates` in BOTH repos
(Fleet from main f93ed3f, RouteMind-app from main ce7f65a). Build recipe / machine gotchas:
docs/tracking-fix-progress.md (PUB_CACHE, flutter 3.50.1, MSYS_NO_PATHCONV, mapbox 2.24.3 override).

## Decisions
- Supabase Storage rejects files > 50 MB on this project (probe: 60 MB → 413 EntityTooLarge; probe bucket
  deleted). The universal APK is ~119 MB → every release is stored as **≤ 40 MB parts** in the private
  bucket `app-releases` (`releases/<build>/part-NNN`); the app downloads the parts in order (HTTP Range
  resume inside a part, finished parts kept), joins them and checks the SHA-256 of the whole APK.
- The backend inspects every upload itself (downloads the parts): SHA-256, size, package name,
  versionName/versionCode (binary AndroidManifest) and the v2/v3 signer certificate SHA-256. The
  dashboard warns when the signer differs from the previous release (Android would refuse the update).
- Release key: `C:\Users\ibrah\RouteMind_KEYS\routemind-release.jks` (PKCS12, alias routemind, RSA 4096,
  cert SHA-256 7B:82:A7:F9:…:A0:0D) + key.properties (same folder, copied to android/key.properties,
  gitignored). Release builds FAIL without it (gradle taskGraph check), no debug fallback.

## Status (final, 2026-11-29 22:45 local)
| Step | State |
|---|---|
| Pull both repos | done |
| Keystore + signing config | done; guard verified: release build without android/key.properties stops after 30 s with "RELEASE SIGNING KEY MISSING"; no key file tracked or in history |
| Backend | done, on main 7cb6090: migration 051 APPLIED to prod, app_updates router (+9 API paths → 126), readiness in /drivers, Trip debug text for ready.* / update.* |
| Dashboard | done, on main 7cb6090: App releases page (super admin, manage_app_releases), Phone column + readiness panel in Drivers |
| App | done, RouteMind-app main e7cf251 (fast-forward of feat/readiness-and-updates): readiness screen + in-trip alerts, in-app updates (40 MB parts, Range resume, SHA-256, PackageInstaller), Xiaomi/HyperOS "Danger" guide, formal MSA/English copy. 342 tests pass (20 render-only skipped). |
| Deploy | Railway GET / commit 7cb60900035f; Vercel Production 7cb6090 success; CI green |
| Device run (Redmi 12, HyperOS) | readiness 7/12 → 12/12, trip with location-off alert, full in-app update 1.3.0 → 1.3.1 incl. interrupted download resume; test release deleted |
| Final APK | 1.3.0 build 4, release key 7B82…A00D, SHA-256 3ee768fc…; C:/Users/ibrah/RouteMind_DEMO/RouteMind_Fleet_Driver_v1.3.0+4_release.apk; installed on the Redmi |
| First real release | 1.3.0 build 4 PUBLISHED (optional, 3 parts) via the App releases page; /app/update: build 3 → offered, 4/5 → none |
| Smoke | qa/smoke.py 13/13 PASS (EXPECTED_PATHS 126; super admin without password skipped) |
| Cleanup | session4 ledger fixtures + trip a7a11874 deleted (real data untouched: 44 trips same id checksum, 8352 pings, 7 orgs); temporary qa_ super admin deleted (release created_by set to null); _qa files, launch.json, exclude lines, dev servers removed |

## Gotchas this session
- Laptop restarted once (2026-11-29 ~19:30): nothing lost; commit redone. Push branches early.
- App commits: the committed pubspec.lock must keep mapbox 2.25.1 → copy scratch `pubspec.lock.commit`
  (HEAD lock + crypto/path_provider as "direct main") before `git add`, then restore the local
  2.24.3 lock for building.
- http `Response.body` may decode as Latin-1: the update client decodes `bodyBytes` as UTF-8.
- Test overrides: tests/test_releases.py installs its fake auth per test class (shared FastAPI app).

## Session log (continued after the restart, 2026-11-29 evening)
- Fleet main = bf1adc0 deployed (Railway GET / commit bf1adc0, Vercel Production bf1adc0, CI green).
- Migration 051 APPLIED to prod (dry run → apply → apply again). Checksums of trips / location_pings /
  stop_visits / profiles / organizations / alerts / super_admins identical; only storage.buckets +1 (app-releases).
- Real Storage probe: signed-URL raw PUT of a 40 MB part = 200, Range GET = 206 (object deleted).
- OWNER REQUEST mid-way: all user-facing text → simplified MSA + formal English, no emojis, one term per
  concept (الحافلة / الهاتف / المسار / النظام). Done in app (ce0ab4a, test/copy_standard_test.dart guards
  every string in lib/) and dashboard (86c9a96 on the feature branch: SVG icons replace emoji, formal EN).
  Screenshots regenerated → C:/Users/ibrah/RouteMind_DEMO/screens_readiness/app (88).
- qa_ fixtures: qa/out/session4_fixtures.json (orgs qa-longrun-uni + qa-auth-school), PLUS a temporary qa_
  super admin (qa_release_admin@example.com, manage_app_releases only; session via admin magic link, no
  password) recorded in the same ledger under "super_admin" — DELETE at cleanup (super_admins row + auth user).
- Phone test without typing a password: lib/main_qa.dart (test-only entrypoint) + --dart-define token minted
  for qa_drv1_u (8 h). The shipped APK is built from lib/main.dart.
- Local dashboard for the release upload: `npx next dev -p 3011` with NEXT_PUBLIC_API_URL=prod; the qa_ admin
  session is served from fleet-dashboard/public/_qa/ (git-excluded via .git/info/exclude) — delete after.
- Old debug app uninstalled from the Redmi (owner's instruction).

- Final (22:20–22:45): final 1.3.0+4 built from e7cf251 and checked with apk_inspect; adb install on the
  Redmi needed the uninstall of the 1.3.1 test build (newer versionCode). Published as the first real release
  through the local dashboard (qa_ admin session), then the qa_ admin was deleted.
- NOTE for drivers on 1.2.0+3: that APK was signed with the DEBUG key (b17be293…), so 1.3.0 cannot install over
  it: uninstall 1.2.0 once, install 1.3.0 by hand; from 1.3.0 on, updates come from inside the app.
- Machine: qa/db.py runs with C:/Python314/python.exe WITHOUT -I (psycopg is in the user site); API scripts
  with fleet-management/venv/Scripts/python.exe.
- Standing qa harness kept (created 2026-11-24, not by this session): orgs qa-longrun-uni / qa-auth-school with
  10 qa_ profiles, and qa_superadmin_longrun@example.com.

## Admin password reset (2026-11-30, main fd95808)
- Backend: account_reset.py + routers/accounts.py. GET /accounts/{id}/sign-in (org code + username, or email for
  students/parents; never the password; `can_reset`), POST /accounts/{id}/reset-password; super admin:
  /admin/accounts/{id}/... (manage_orgs or view_all). Same org only (another org = 404); drivers/supervisors need
  manage_drivers, students/parents manage_passengers, staff manage_users; owner only by a super admin; never yourself.
- Reset = generated password (lowercase + digits 2-9, no 0/o/1/l/i, `xxxx-xxxx-xxxx`, ~59 bits) -> admin
  update_user_by_id -> global sign-out (password grant with the new password, then /auth/v1/logout?scope=global;
  old access + refresh tokens fail at once) -> one audit_log row `account.password_reset` (meta: role, actor_kind,
  signed_out, impersonated_by; never the password). Rate limits from audit_log: 3 per account and 10 per admin per
  15 min (429). No migration.
- Dashboard: components/AccountAccess.tsx in the driver/supervisor edit window, university student edit window,
  staff user edit window (Settings > Users), a "Sign-in details" button on each parent card, and a lock button on
  the super-admin Drivers list. One-time credentials card: copy per field, Copy all (formal AR/EN message incl. the
  app's user type), Send via WhatsApp (wa.me; local 01x numbers -> 20...).
- Tests: tests/test_account_reset.py 7/7 (backend total 246 OK); tsc clean; next build OK. qa/smoke.py EXPECTED_PATHS 147.
- Deploy: Railway GET / commit fd95808fb644; Vercel Production fd95808 success; CI green. App unchanged (no APK).
- Live check (qa-longrun-uni, temporary qa_reset_check driver): 13/13 PASS (old password 200 before; School org 404;
  reset 200 signed_out; new credentials 200; old password 401; old access token 401; old refresh 401
  refresh_token_not_found; audit row without password). Driver, auth user and its audit rows deleted (0 left).
