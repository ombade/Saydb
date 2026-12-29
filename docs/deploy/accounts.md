# Accounts for the public demo (P4-03)

The demo runs on free tiers (LLD 21.3): the web app on Vercel, the API on Render, two Neon Postgres projects, and Groq for the model. None of the steps should ask for a card. If one does, stop and tell Claude. You create every account. Claude never signs up, pays, or types card details.

**Where the values go.** Each step ends with values to copy. Put them in your local `.env` (gitignored) under the names given, and nowhere else: not in chat, an issue, or a commit. The later tasks read them from `.env`. P4-04 sets up Neon, and in P4-05 you type the secrets into Render's own form, and the API reads them from there.

When you're done, tell Claude "accounts are ready". Claude then checks that every name below is set in `.env`, without printing any value.

Expect about 30 minutes. The order matters in one place: Vercel comes before the GitHub app, because the app needs the web address.

## 1. Render (the API)

Render's free plan needs no card according to [Render's own comparison](https://render.com/articles/platforms-with-a-real-free-tier-for-developers-in-2026.md) (checked 29 Dec 2026). If it asks for one, stop and tell Claude; don't enter it.

1. Sign up at <https://render.com> with your GitHub account, and stay on the free **Hobby** workspace.
2. When Render asks for access to GitHub, choose **Only select repositories** and pick `Saydb`.
3. Don't create a service yet. P4-05 adds a `render.yaml` file that describes it, and tells you when to click **New → Blueprint**. Render then asks for the secret values in its own form.
4. Pick one **region** for the API, close to where the Neon projects will be (step 2). Render's names are `oregon`, `ohio`, `virginia`, `frankfurt` and `singapore`. For example `virginia`, with Neon on AWS `us-east-1`.

What the free plan gives ([docs](https://render.com/docs/free)): 512 MB of memory, a tenth of a CPU and 750 hours a month, enough for one service running all month. The service sleeps after 15 minutes without visitors, and the next visitor waits while it starts: about 2 minutes when we ran the API under the same limits on a laptop, where a question then took 30 to 45 seconds. Render may restart it at any time, and may suspend it for unusually high traffic to an outside database, which Neon is.

Into `.env`:

```
DBSAY_DEPLOY_RENDER_REGION=<region, for example virginia>
```

## 2. Neon (platform database and sample database)

Two projects, so the sample database that visitors' questions run against shares nothing with the platform data (tenants, sealed credentials, audit).

1. Sign up at <https://neon.tech> (signing in with GitHub works). The free plan is enough.
2. Create project **`dbsay-platform`**: Postgres 17 or 18 (the tests pass on both), the region nearest your Render region.
3. Create project **`dbsay-sample`**: the same version, the same region.
4. For each project, open **Connect** (on the project dashboard). Pick the default branch and database, the owner role (`neondb_owner`), and turn **connection pooling off**, because P4-04's setup scripts create roles and extensions. Copy the connection string.

You don't create any roles yourself. P4-04 creates the app role without `BYPASSRLS`, the read and sandbox roles on the sample, and runs the migrations, all from these two strings.

Into `.env`:

```
DBSAY_DEPLOY_PLATFORM_ADMIN_URL=<dbsay-platform connection string, owner role, no pooling>
DBSAY_DEPLOY_SAMPLE_ADMIN_URL=<dbsay-sample connection string, owner role, no pooling>
```

If the free plan offers only one project when you sign up, stop here and tell Claude. The fallback is one project with two databases, which changes P4-04.

## 3. Vercel (the web app)

1. Sign up at <https://vercel.com> with your GitHub account, on the **Hobby** plan.
2. **Add New → Project**, import the `Saydb` repository, set **Root Directory** to `apps/web`, and let it detect Vite. Deploy. The first build works but can't reach an API yet; P4-07 adds the `/api` rewrite, the headers and the demo settings.
3. Note the production address Vercel gives the project, such as `https://dbsay.vercel.app`.

Into `.env`:

```
DBSAY_DEPLOY_WEB_URL=<the production address, with https:// and no trailing slash>
```

## 4. GitHub OAuth app (sign-in on the demo)

This is a second app, separate from the local one in P3-04, because its callback goes to the public address.

1. GitHub → **Settings → Developer settings → OAuth Apps → New OAuth App**.
2. **Application name**: `dbsay demo`. **Homepage URL**: the web address from step 3. **Authorization callback URL**: the web address followed by `/api/v1/auth/github/callback`.
3. Register it, copy the **Client ID**, then **Generate a new client secret** and copy it. GitHub shows the secret once.

Into `.env`:

```
DBSAY_DEPLOY_GITHUB_CLIENT_ID=<client ID>
DBSAY_DEPLOY_GITHUB_CLIENT_SECRET=<client secret>
```

## 5. Model key (Groq)

Use a new key for the demo, not the development `GROQ_KEY`, so you can revoke it alone if it leaks. It doesn't bring its own quota: Groq's [limits](https://console.groq.com/docs/rate-limits) apply to the whole organization. A key from the same organization shares the daily limit with development, so an eval run can use up the demo's questions for the day, and the other way round.

1. <https://console.groq.com> → **API Keys → Create API Key**, named `dbsay-demo`.

Into `.env`:

```
DBSAY_DEPLOY_LLM_BASE_URL=https://api.groq.com/openai/v1
DBSAY_DEPLOY_LLM_MODEL=openai/gpt-oss-120b
DBSAY_DEPLOY_LLM_SMALL_MODEL=openai/gpt-oss-20b
DBSAY_DEPLOY_LLM_API_KEY=<the new key>
```

On the free tier, a model gets 100 requests a day (ADR 0001), and an uncached question can take up to 8. So the demo answers roughly 12 to 30 new questions a day before Groq refuses. The "try these" questions and table descriptions come from the reply cache after the first visitor (P4-01a), until the instance restarts. P4-09 checks that a refusal from Groq shows a plain message. A paid Groq plan, or Grok through the same settings, lifts the limit; that is your call.

## Checklist

| Name in `.env` | From |
| --- | --- |
| `DBSAY_DEPLOY_RENDER_REGION` | step 1 |
| `DBSAY_DEPLOY_PLATFORM_ADMIN_URL` | step 2 |
| `DBSAY_DEPLOY_SAMPLE_ADMIN_URL` | step 2 |
| `DBSAY_DEPLOY_WEB_URL` | step 3 |
| `DBSAY_DEPLOY_GITHUB_CLIENT_ID` | step 4 |
| `DBSAY_DEPLOY_GITHUB_CLIENT_SECRET` | step 4 |
| `DBSAY_DEPLOY_LLM_BASE_URL` | step 5 |
| `DBSAY_DEPLOY_LLM_MODEL` | step 5 |
| `DBSAY_DEPLOY_LLM_SMALL_MODEL` | step 5 |
| `DBSAY_DEPLOY_LLM_API_KEY` | step 5 |

Also done, with nothing to copy: Render can read the `Saydb` repository (step 1.2).

The demo's own secrets, its JWT secret and master key, are made in P4-05 and stored only in Render. They are never written to `.env`, so the demo's key is not the local one.

## Creating the API on Render (P4-05)

After `uv run python scripts/setup_neon.py` has set up the databases, `.env` holds every value Render asks for.

1. In Render, choose **New → Blueprint**, pick the `Saydb` repository and the branch `phase-4`. Render reads `render.yaml`.
2. Render asks for six values. Copy each from `.env`, without quotes:

| Render asks for | Name in `.env` |
| --- | --- |
| `DBSAY_API_DATABASE_URL` | `DBSAY_DEPLOY_DATABASE_URL` |
| `DBSAY_API_SAMPLE_READ_DSN` | `DBSAY_DEPLOY_SAMPLE_READ_DSN` |
| `DBSAY_API_SAMPLE_WRITE_DSN` | `DBSAY_DEPLOY_SAMPLE_WRITE_DSN` |
| `DBSAY_API_GITHUB_CLIENT_ID` | `DBSAY_DEPLOY_GITHUB_CLIENT_ID` |
| `DBSAY_API_GITHUB_CLIENT_SECRET` | `DBSAY_DEPLOY_GITHUB_CLIENT_SECRET` |
| `DBSAY_API_LLM_API_KEY` | `DBSAY_DEPLOY_LLM_API_KEY` |

Never copy the two `_ADMIN_URL` values or `DBSAY_DEPLOY_MIGRATION_URL` into Render: those logins can change the tables, and the API must not have them.

3. Apply it. The first build takes several minutes. Then copy the service's `onrender.com` address and give it to Claude; it isn't a secret.
