# One image for the api, the pipeline worker and the executor; compose picks the command.
# Build from the repository root: docker build -f infra/deploy/api.Dockerfile .
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv UV_PYTHON_DOWNLOADS=never
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages/sdk packages/sdk
COPY apps/api apps/api
# Only the API package and what it needs, installed as wheels, without dev tools.
RUN uv sync --frozen --no-dev --no-editable --package dbsay-api

FROM python:3.12-slim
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
