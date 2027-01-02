# Replacing secrets

**If a secret leaked** (in git, a log, a chat or a screenshot), treat it as stolen: replace it at the provider now, then clean up. The repository is public, and removing a commit doesn't remove copies.

1. Create the new value at the provider.
2. Put it where it's used: Railway variables, Vercel variables, GitHub Actions secrets, and your local `.env`.
3. Redeploy and check that sign-in, the map and notifications work.
4. Revoke the old value.
5. After a leak, look through the provider's logs for use you don't recognise, and write down what happened.

For a leak of the Supabase service key, revoke first and accept the short outage.

| Secret | Gives access to | Notes |
|---|---|---|
| `SUPABASE_SERVICE_KEY` | The whole database; skips row-level security | Most important. Also in GitHub Actions. |
| `SUPABASE_ANON_KEY` | Sign-in requests | Replacing a legacy key can affect both keys; check in Supabase first |
| `IMPERSONATION_SECRET` | Acting as an organization's owner | Any long random value: `openssl rand -hex 32`. Current sessions of this kind end. |
| `DOCKERHUB_TOKEN` | Publishing our image | Limit it to read and write, not delete |
| `RAILWAY_TOKEN` | Deploying production | A project token, not an account token |
| `RENOVATE_TOKEN` | Changing code through branches | This repository only, with an expiry date |
| `EMAIL_API_KEY` | Sending mail in our name | |
| `WHATSAPP_VERIFY_TOKEN` | The WhatsApp webhook | Change it at Meta at the same time |
| `VAPID_PRIVATE_KEY`, `FCM_SERVICE_ACCOUNT` | Push notifications | With a new VAPID key, browsers must subscribe again |

Replace each one yearly, and when someone who knew it leaves. Image signing and AWS access from GitHub use short-lived identities, so they have no secret to replace.
