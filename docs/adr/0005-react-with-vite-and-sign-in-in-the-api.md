# 0005: The dashboard is React with Vite, and sign-in lives in the API

Date: 22 December 2026. Status: decided by the owner.

## Problem

LLD 2 and 16 planned the dashboard on Next.js, with Auth.js in the Next.js server signing the JWT that FastAPI checks. That is a second server, in Node, next to FastAPI, which already does all the server work. The owner wants the frontend in plain React with Vite, to keep it simple to change and customise.

## Decision

- `apps/web` is a single-page app: React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query, React Router. The build is static files. API types still come from FastAPI's OpenAPI schema (openapi-typescript).
- The browser reaches the API on the same origin, under `/api`: the Vite dev server proxies it locally, the compose `web` service does in the full profile, and a Vercel rewrite does in the demo. No cross-site requests, so no CORS for the dashboard.
- GitHub sign-in moves into FastAPI: `GET /v1/auth/github/start` redirects to GitHub with a random `state` held in a short-lived httpOnly cookie; `GET /v1/auth/github/callback` checks the state, exchanges the code with the client secret on the server, finds or creates the user, creates their tenant on first sign-in, and sets the session.
- The session is an HS256 JWT (`sub`, `tenant_id`, `role`, `exp` one hour) in a cookie that is httpOnly, `SameSite=Lax`, `Path=/`, and `Secure` outside local development. JavaScript never sees it. `POST /v1/auth/logout` clears it; `POST /v1/auth/tenant` switches to another tenant the user belongs to.
- Requests that change something must carry `X-Requested-With: dbsay`. A cross-site form can't set that header, and a cross-site script would need a CORS preflight, which the API refuses. With `SameSite=Lax` this is the CSRF defence.
- End-to-end tests sign in through `POST /v1/auth/test-login`, which exists only when `DBSAY_API_TEST_LOGIN=true` and is refused when `environment` is `production`.

## Consequences

- One server to run and secure. The GitHub client secret and the JWT secret live only in the API's environment.
- The API owns more: the OAuth exchange, the state check and the cookie settings are ours to test (P3-04).
- The bearer header is still accepted for scripts and tests; the browser uses the cookie.
- No server rendering: the first load shows a loading state before data arrives. For a signed-in dashboard that is acceptable.
