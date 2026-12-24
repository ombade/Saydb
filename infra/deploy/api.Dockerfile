# One image for the api, the pipeline worker and the executor; compose picks the command.
# Build from the repository root: docker build -f infra/deploy/api.Dockerfile .
# Stage `runtime` is what compose runs. Stage `production` (the default) adds the embedding
# model and listens on $PORT, for Cloud Run in demo mode (LLD 21.3): `make image`.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv UV_PYTHON_DOWNLOADS=never
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages/sdk packages/sdk
COPY apps/api apps/api
# Only the API package and what it needs, installed as wheels, without dev tools.
RUN uv sync --frozen --no-dev --no-editable --package dbsay-api

FROM python:3.12-slim AS runtime
# The cache directory exists before a volume is mounted on it, so the volume belongs to dbsay.
RUN useradd --create-home --uid 10001 dbsay && install -d -o dbsay -g dbsay /home/dbsay/.cache
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 HF_HOME=/home/dbsay/.cache/huggingface
USER dbsay
WORKDIR /home/dbsay
EXPOSE 8000
# uvicorn trusts X-Forwarded-For only from FORWARDED_ALLOW_IPS (127.0.0.1 unless set), so a
# client can't pick the address the rate limit counts.
CMD ["uvicorn", "dbsay_api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers"]

FROM runtime AS production
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
# Downloaded at build time as the dbsay user, so a cold start reads it from disk instead of
# fetching 70 MB, and no model download can fail at run time. The model must be the one the
# API embeds with (DBSAY_API_EMBEDDING_MODEL), or searches miss.
RUN python -c "import sys; from dbsay.embeddings.fastembed_impl import FastEmbedder; \
FastEmbedder(sys.argv[1]).embed_query('warm up')" "$EMBEDDING_MODEL"
ENV DBSAY_API_EMBEDDING_MODEL=$EMBEDDING_MODEL HF_HUB_OFFLINE=1 PORT=8080
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz', timeout=2)"]
# A shell so that $PORT, which Cloud Run sets, reaches uvicorn; exec so uvicorn gets signals.
CMD ["sh", "-c", "exec uvicorn dbsay_api.app:create_app --factory --host 0.0.0.0 --port \"$PORT\" --proxy-headers"]
