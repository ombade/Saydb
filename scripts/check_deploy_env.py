"""Say which deploy settings from docs/deploy/accounts.md are in .env: names only, never values.

`uv run python scripts/check_deploy_env.py`. Exits 1 if any is missing or empty.
"""

import sys
from pathlib import Path

from dotenv import dotenv_values

NEEDED = (
    "DBSAY_DEPLOY_GCP_PROJECT",
    "DBSAY_DEPLOY_GCP_REGION",
    "DBSAY_DEPLOY_PLATFORM_ADMIN_URL",
    "DBSAY_DEPLOY_SAMPLE_ADMIN_URL",
    "DBSAY_DEPLOY_WEB_URL",
    "DBSAY_DEPLOY_GITHUB_CLIENT_ID",
    "DBSAY_DEPLOY_GITHUB_CLIENT_SECRET",
    "DBSAY_DEPLOY_LLM_BASE_URL",
    "DBSAY_DEPLOY_LLM_MODEL",
    "DBSAY_DEPLOY_LLM_SMALL_MODEL",
    "DBSAY_DEPLOY_LLM_API_KEY",
)


def main() -> None:
    values = dotenv_values(Path(__file__).parents[1] / ".env")
    missing = [name for name in NEEDED if not values.get(name)]
    for name in NEEDED:
        sys.stdout.write(f"{'missing' if name in missing else 'set':8} {name}\n")
    if missing:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
