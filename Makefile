COMPOSE := docker compose --env-file .env -f infra/docker-compose.yml
DATASET ?= pagila
ARGS ?=

.PHONY: setup hooks up up-full check-isolation down reset-db lint fmt typecheck test test-int eval clean

setup: ## install Python dependencies and git hooks
	uv sync --locked
	uv run python scripts/init_env.py
	$(MAKE) hooks

hooks: ## install the pre-commit and commit-msg hooks
	uv run pre-commit install

up: ## start the local databases, seeding them on first run
	infra/sample-data/fetch.sh
	uv run python infra/sample-data/scale/generate.py
	$(COMPOSE) up -d --wait

up-full: up ## the databases plus the api, the pipeline worker and the executor (LLD 15.1)
	$(COMPOSE) --profile full up -d --build --wait

check-isolation: ## prove the executor and the api can only reach their own networks
	scripts/check_isolation.sh

down: ## stop everything compose started
	$(COMPOSE) --profile full down

reset-db: ## delete the local database volumes and rebuild from scratch
	$(COMPOSE) --profile full down --volumes
	$(MAKE) up

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy --strict packages/sdk/src apps/api/src
	uv run mypy packages/sdk/tests examples scripts scripts/hooks/commit-msg infra/sample-data/scale/generate.py
	# Separately: both test folders have a top-level conftest, which mypy counts as one module.
	uv run mypy apps/api/tests

test: ## unit tests only
	uv run pytest -m "not integration and not eval and not slow"

test-int: ## integration tests (needs make up)
	uv run pytest -m integration

eval: ## run an eval dataset (from P1-08)
	uv run python -m dbsay.evals --dataset $(DATASET) $(ARGS)

clean: ## remove caches and build output, not the LLM cache in .cache
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage dist build
	find . -name __pycache__ -type d -not -path './.venv/*' -prune -exec rm -rf {} +
