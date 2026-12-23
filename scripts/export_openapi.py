"""Write the API's OpenAPI schema to build/openapi.json, for the web client's types.

No server, database or secret is needed: the schema comes from the routes alone.
    uv run python scripts/export_openapi.py
"""

import json
from pathlib import Path

from dbsay_api.app import create_app
from dbsay_api.services import Services
from dbsay_api.settings import ApiSettings

TARGET = Path(__file__).parents[1] / "build" / "openapi.json"


def main() -> None:
    schema = create_app(services=Services(settings=ApiSettings())).openapi()
    TARGET.parent.mkdir(exist_ok=True)
    TARGET.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
