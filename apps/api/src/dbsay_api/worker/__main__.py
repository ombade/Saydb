"""Start a worker: `python -m dbsay_api.worker pipeline` or `python -m dbsay_api.worker executor`.

Both read the API's `DBSAY_API_*` settings. They differ in what they may hold (LLD 15.1):

- pipeline: the platform database, the model and the embedder; no master key, so it can't open
  a customer database. It reaches them through executor tasks, like the API.
- executor: the master key and the egress settings; no platform database. It refuses to start
  if `DBSAY_API_DATABASE_URL` is set, so a configuration mistake can't hand it that access.

Threads, not processes: the context holds a Redis client and an engine, which must not be
shared across a fork.
"""

import sys
from collections.abc import Sequence

from dbsay.errors import ConfigError
from dbsay.llm import OpenAICompatClient
from dbsay.security.crypto import LocalKeyProvider
from redis import Redis

from dbsay_api.databases import RemoteOpener
from dbsay_api.platform_db import engine_for
from dbsay_api.settings import ApiSettings
from dbsay_api.worker.celery_app import (
    EXECUTOR_QUEUE,
    PIPELINE_QUEUE,
    DbSayCelery,
    WorkerContext,
    make_celery,
)
from dbsay_api.worker.ingestion import INGEST, Ingestion

CONCURRENCY = 4
USAGE = "usage: python -m dbsay_api.worker pipeline|executor\n"


def pipeline_context(settings: ApiSettings, app: DbSayCelery, redis: Redis) -> WorkerContext:
    """Raises ConfigError without the platform database."""
    if settings.database_url is None:
        raise ConfigError(
            "the pipeline worker needs the platform database", hint="Set DBSAY_API_DATABASE_URL."
        )
    from dbsay.embeddings.fastembed_impl import FastEmbedder  # heavy, and only needed here

    engine = engine_for(settings.database_url.get_secret_value())
    llm_config = settings.llm()
    llm = OpenAICompatClient(llm_config) if llm_config is not None else None
    ingestion = Ingestion(
        RemoteOpener(app, redis),
        engine,
        FastEmbedder(settings.embedding_model),
        llm=llm,
        model=llm_config.model if llm_config else None,
    )
    return WorkerContext(redis=redis, engine=engine, handlers={INGEST: ingestion})


def executor_context(
    settings: ApiSettings, keys: LocalKeyProvider | None, redis: Redis
) -> WorkerContext:
    """Raises ConfigError with the platform database set, or without the master key."""
    if settings.database_url is not None:
        raise ConfigError(
            "the executor must not have the platform database",
            hint="Remove DBSAY_API_DATABASE_URL from the executor's environment.",
        )
    if keys is None:
        raise ConfigError("the executor needs the master key", hint="Set DBSAY_MASTER_KEY.")
    return WorkerContext(redis=redis, keys=keys, egress=settings.egress())


def main(arguments: Sequence[str]) -> int:
    if len(arguments) != 1 or arguments[0] not in {PIPELINE_QUEUE, EXECUTOR_QUEUE}:
        sys.stderr.write(USAGE)
        return 2
    role = arguments[0]
    settings = ApiSettings.from_environment()
    if settings.redis_url is None:
        sys.stderr.write("set DBSAY_API_REDIS_URL\n")
        return 2
    url = settings.redis_url.get_secret_value()
    app, redis = make_celery(url), Redis.from_url(url)
    if role == PIPELINE_QUEUE:
        app.context = pipeline_context(settings, app, redis)
    else:
        app.context = executor_context(settings, LocalKeyProvider.from_environment(), redis)
    app.worker_main(
        ["worker", "-Q", role, "--pool=threads", f"--concurrency={CONCURRENCY}", "-n", f"{role}@%h"]
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
