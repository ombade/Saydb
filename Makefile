COMPOSE := docker compose --env-file .env -f infra/docker-compose.yml
# pnpm through corepack, pinned in apps/web/package.json, so nothing is installed globally.
WEB := corepack pnpm@10.34.10 --dir apps/web
DATASET ?= pagila
ARGS ?=

.PHONY: setup hooks image up up-full check-isolation web-dev e2e-up e2e e2e-demo-up e2e-demo web-build web-api web-api-check down reset-db lint fmt typecheck test test-int eval clean

setup: ## install Python dependencies and git hooks
	uv sync --locked
	uv run python scripts/init_env.py
	$(WEB) install --frozen-lockfile
	$(MAKE) hooks

hooks: ## install the pre-commit and commit-msg hooks
	uv run pre-commit install

image: ## the production api image (P4-02): the model baked in, listens on $$PORT
	docker build -f infra/deploy/api.Dockerfile -t dbsay-api:production .

up: ## start the local databases, seeding them on first run
	infra/sample-data/fetch.sh
	uv run python infra/sample-data/scale/generate.py
	uv run python infra/sample-data/shop/generate_shop.py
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
	$(WEB) lint

fmt:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy --strict packages/sdk/src apps/api/src
	uv run mypy packages/sdk/tests examples scripts scripts/hooks/commit-msg infra/sample-data/scale/generate.py infra/sample-data/shop/generate_shop.py
	# Separately: both test folders have a top-level conftest, which mypy counts as one module.
	uv run mypy apps/api/tests
	$(WEB) typecheck

test: ## unit tests only
	uv run pytest -m "not integration and not eval and not slow"
	$(WEB) test

web-dev: ## the dashboard on :5173, proxying /api to the compose api (make up-full)
	VITE_TEST_LOGIN=true $(WEB) dev

web-build: ## the dashboard's static files, in apps/web/dist
	$(WEB) build

web-api: ## regenerate the dashboard's API types from the FastAPI routes
	uv run python scripts/export_openapi.py
	$(WEB) api:types

web-api-check: web-api ## fail if the committed API types are behind the routes
	git diff --exit-code apps/web/src/api/schema.ts

e2e-up: ## the full stack for browser tests: test sign-in on, questions answered from a replay file
	DBSAY_API_TEST_LOGIN=true DBSAY_API_LLM_REPLAY_FILE=/replay/replay.json $(MAKE) up-full

e2e: ## browser tests against the stack `make e2e-up` started
	E2E_PAGILA_READ_DSN="$$(uv run python scripts/e2e_env.py read)" \
	E2E_PAGILA_WRITE_DSN="$$(uv run python scripts/e2e_env.py write)" $(WEB) exec playwright test

e2e-demo-up: ## the same stack with the api in demo mode (LLD 21.3)
	DBSAY_API_TEST_LOGIN=true DBSAY_API_LLM_REPLAY_FILE=/replay/replay.json \
	$(COMPOSE) -f infra/docker-compose.demo.yml --profile full up -d --build --wait

e2e-demo: ## browser tests of demo mode against the stack `make e2e-demo-up` started
	E2E_DEMO=1 $(WEB) exec playwright test

test-int: ## integration tests (needs make up)
	uv run pytest -m integration

eval: ## run an eval dataset (from P1-08)
	uv run python -m dbsay.evals --dataset $(DATASET) $(ARGS)

clean: ## remove caches and build output, not the LLM cache in .cache
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage dist build
	find . -name __pycache__ -type d -not -path './.venv/*' -prune -exec rm -rf {} +
