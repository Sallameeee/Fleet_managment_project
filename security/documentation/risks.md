# What this layer doesn't cover

This repository is public. **Don't describe unfixed weaknesses here:** keep them in code scanning or a private place.

| Limit | What would close it |
|---|---|
| A failed check doesn't stop a merge or a deployment yet | Clear or accept the findings, then require the checks ([setup.md](setup.md), step 1) |
| Code pushed straight to `main`, without a pull request, is scanned only on the next schedule | Protect `main` and require the checks |
| No runtime monitoring: Railway and Vercel don't allow Falco | A server of our own |
| The dashboard is built by Vercel, so it isn't signed | Publish it as a container image |
| Railway pulls `:latest` shortly after we verify it; the tag could change in between | Deploy by digest |
| Most Python packages have no fixed version, so two builds can differ and OSV can't check them. Trivy checks what was really installed. | A lock file with exact versions |
| ZAP has no account, so it doesn't test what signed-in users can reach, or whether one organization can read another's data | Test accounts on a staging copy, and API tests for access rules |
| The driver and passenger apps' own code isn't in this repository | The same scans where that code lives |
| Supabase, Railway and Vercel settings aren't checked | A manual review every quarter: who has access, two-factor sign-in, backups |
| Scanners find known patterns, not mistakes in business logic | Code review, and a penetration test before large customers |

Review this page every quarter and after each change of hosting.
