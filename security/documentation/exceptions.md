# Exceptions

An exception accepts one finding for a limited time. It lives in `security/exceptions.toml`, so git records who added it and who approved it.

```toml
[[exception]]
tool = "trivy"
id = "CVE-2026-12345"
path = "fleet-management/*"
owner = "github-username"
reason = "The vulnerable function is never called; checked in PR #123."
expires = 2027-03-31
```

- `tool` is the name used with `scan.sh`, or `zap`. `id` is exactly as reported.
- `path` is optional. Without it, the exception covers every file.
- `owner` is the person who answers for it, not a team.
- `reason` says why the risk is acceptable now, or what protects us meanwhile.
- `expires` is at most 180 days away (`max_exception_days` in `policy.toml`).

**Process:** add the entry in a pull request, have someone other than the owner approve it, and merge. A Critical finding also needs the approval of whoever is responsible for the product.

**When it expires, every scan fails,** in report mode too, until the entry is removed or renewed with a fresh reason.
