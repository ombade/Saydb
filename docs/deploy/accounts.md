# Accounts for the public demo (P4-03)

The demo runs on free tiers (LLD 21.3): the web app on Vercel, the API on Google Cloud Run, two Neon Postgres projects, and Groq for the model. You create every account. Claude never signs up, pays, or types card details.

**Where the values go.** Each step ends with values to copy. Put them in your local `.env` (gitignored) under the names given, and nowhere else: not in chat, an issue, or a commit. The later tasks read them from `.env`. P4-04 sets up Neon, and P4-05 copies the secrets into Google Secret Manager, from which Cloud Run reads them.

When you're done, tell Claude "accounts are ready". Claude then checks that every name below is set in `.env`, without printing any value.

Expect about 40 minutes. The order matters in one place: Vercel comes before the GitHub app, because the app needs the web address.

## 1. Google Cloud (Cloud Run, Artifact Registry, Secret Manager)

Cloud Run needs a billing account even within the free tier, so this is the one step that asks for a card.

1. Go to <https://console.cloud.google.com>, sign in, and create a project, for example `dbsay-demo`. Note the **project ID**; it can differ from the name.
2. **Billing**: link a billing account to the project. Card details stay between you and Google.
3. **Billing → Budgets & alerts → Create budget**: scope it to this project, set a low amount (for example 5 USD a month), and keep the default alerts at 50%, 90% and 100%, sent to billing admins by email. A budget only sends alerts; it doesn't stop spending. P4-09 checks the caps that do (one instance at most, daily question limits).
4. **APIs & Services → Enable APIs**: Cloud Run Admin API, Artifact Registry API, Secret Manager API, IAM Service Account Credentials API, and Cloud Resource Manager API. The last two are for the keyless deploys from GitHub Actions in P4-06.
5. Pick one **region** for everything, close to where the Neon projects will be (step 2). For example `us-east1`, with Neon on AWS `us-east-1`.
6. Install the gcloud CLI on this machine (<https://cloud.google.com/sdk/docs/install>), then run `gcloud auth login` and `gcloud config set project <project ID>`. P4-05's script uses your login. No service account key is made or downloaded at any point.

Costs to expect: Cloud Run's free tier covers a demo at one instance with CPU only during requests. Artifact Registry is free up to 0.5 GB, and the image is about 222 MB compressed. Secret Manager is free for six active secret versions, and the demo uses eight, so expect a few cents a month.

Into `.env`:

```
DBSAY_DEPLOY_GCP_PROJECT=<project ID>
DBSAY_DEPLOY_GCP_REGION=<region, for example us-east1>
```

## 2. Neon (platform database and sample database)

Two projects, so the sample database that visitors' questions run against shares nothing with the platform data (tenants, sealed credentials, audit).

1. Sign up at <https://neon.tech> (signing in with GitHub works). The free plan is enough.
2. Create project **`dbsay-platform`**: Postgres 17, the region nearest your Cloud Run region.
3. Create project **`dbsay-sample`**: Postgres 17, the same region.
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

Use a new key for the demo, not the development `GROQ_KEY`. You can then revoke it alone if it leaks, and the demo's use doesn't eat the development quota.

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
| `DBSAY_DEPLOY_GCP_PROJECT` | step 1 |
| `DBSAY_DEPLOY_GCP_REGION` | step 1 |
| `DBSAY_DEPLOY_PLATFORM_ADMIN_URL` | step 2 |
| `DBSAY_DEPLOY_SAMPLE_ADMIN_URL` | step 2 |
| `DBSAY_DEPLOY_WEB_URL` | step 3 |
| `DBSAY_DEPLOY_GITHUB_CLIENT_ID` | step 4 |
| `DBSAY_DEPLOY_GITHUB_CLIENT_SECRET` | step 4 |
| `DBSAY_DEPLOY_LLM_BASE_URL` | step 5 |
| `DBSAY_DEPLOY_LLM_MODEL` | step 5 |
| `DBSAY_DEPLOY_LLM_SMALL_MODEL` | step 5 |
| `DBSAY_DEPLOY_LLM_API_KEY` | step 5 |

Also done, with nothing to copy: the budget alert (step 1.3), the five APIs (1.4), and `gcloud auth login` (1.6).

The demo's own secrets, its JWT secret and master key, are generated by P4-05's script and go straight into Secret Manager. They are never written to `.env`, so the demo's key is not the local one.
