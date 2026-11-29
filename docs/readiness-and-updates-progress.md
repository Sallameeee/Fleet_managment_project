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
| Backend | in progress |
| App readiness | pending |
| App updates | pending |
| Dashboard | pending |
| Tests / goldens | pending |
| Device run | pending |
| Merge / deploy / migrate | pending |
| Final APK + first release | pending |
