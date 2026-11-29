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

## Status
| Step | State |
|---|---|
| Pull both repos | done (up to date) |
| Keystore + signing config | done (build.gradle.kts); README.txt written |
| Backend | done — Fleet f94f137 (pushed on feat/readiness-and-updates): 051 migration (dry run OK on prod, NOT applied yet), apk_inspect, releases_logic, readiness_logic, routers/app_updates.py, /drivers readiness column. 110/110 backend tests. |
| App readiness + updates | done — RouteMind-app 3afa542 + d9fa1c0 (pushed). 336 tests pass (20 render-only skipped). 88 screenshots: `flutter test test/readiness_screenshots_test.dart --update-goldens` → test/screens_readiness/ (needs FLUTTER_ROOT=G:/toolbox/flutter-3.50.1). |
| Release build | first 1.3.0+4 build (pre-test-fixes) OK, signer 7b82a7f9…; rebuilding after the fixes |
| Dashboard | pending: App releases page (super admin), readiness column + driver panel |
| Trip debug text for ready.* / update.* events | pending (app_event_text.py) |
| Device run | pending |
| Merge / deploy / migrate | pending |
| Final APK + first release | pending |

## Gotchas this session
- Laptop restarted once (2026-11-29 ~19:30): nothing lost; commit redone. Push branches early.
- App commits: the committed pubspec.lock must keep mapbox 2.25.1 → copy scratch `pubspec.lock.commit`
  (HEAD lock + crypto/path_provider as "direct main") before `git add`, then restore the local
  2.24.3 lock for building.
- http `Response.body` may decode as Latin-1: the update client decodes `bodyBytes` as UTF-8.
- Test overrides: tests/test_releases.py installs its fake auth per test class (shared FastAPI app).
