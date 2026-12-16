.PHONY: hooks

hooks: ## install the pre-commit and commit-msg hooks
	uv run pre-commit install
