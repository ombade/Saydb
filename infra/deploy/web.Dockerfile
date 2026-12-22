# The dashboard: static files built with Vite, served by nginx, which also proxies /api to the
# api service so the browser talks to one origin (ADR 0005).
# Build from the repository root: docker build -f infra/deploy/web.Dockerfile .
FROM node:20.19-alpine AS build
WORKDIR /web
COPY apps/web/package.json apps/web/pnpm-lock.yaml ./
RUN corepack pnpm@10.34.10 install --frozen-lockfile
COPY apps/web/ ./
ARG VITE_TEST_LOGIN=false
ENV VITE_TEST_LOGIN=$VITE_TEST_LOGIN
RUN corepack pnpm@10.34.10 exec vite build

FROM nginx:1.29-alpine
COPY infra/deploy/web.nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
