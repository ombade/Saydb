"""Checks over every route at once (docs/security-review.md): nothing answers without a session
unless it is meant to be public, nothing changes without the CSRF header, and every answer
carries the security headers. No database: these fail before one is needed."""

import re
from collections.abc import Iterator, Sequence
from typing import Any
from uuid import uuid4

import pytest
from dbsay_api.app import create_app
from dbsay_api.settings import ApiSettings
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.routing import BaseRoute

# Public by design: health checks for the platform, the steps of signing in, signing out
# (it only clears a cookie), test sign-in, which answers 404 unless turned on, and the
# mode and suggested questions the web app shows before sign-in.
PUBLIC = {
    ("GET", "/healthz"),
    ("GET", "/readyz"),
    ("GET", "/v1/auth/github/start"),
    ("GET", "/v1/auth/github/callback"),
    ("POST", "/v1/auth/logout"),
    ("POST", "/v1/auth/test-login"),
    ("GET", "/v1/info"),
}
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSRF = {"x-requested-with": "dbsay"}


def walk(routes: Sequence[BaseRoute], prefix: str = "") -> Iterator[tuple[str, str]]:
    """Every (method, path), test sign-in included though it is left out of the schema.
    FastAPI 0.168 keeps an included router wrapped, with the router and its prefix inside."""
    for route in routes:
        if isinstance(route, APIRoute):
            for method in sorted((route.methods or set()) - {"HEAD"}):
                yield method, prefix + route.path
        included = getattr(route, "original_router", None)
        if included is not None:
            context_prefix: str = getattr(route, "include_context").prefix  # noqa: B009
            yield from walk(included.routes, prefix + context_prefix)


def app_routes() -> list[tuple[str, str]]:
    app = create_app(ApiSettings(jwt_secret=SecretStr("k" * 40)))
    return sorted(set(walk(app.routes)))


ROUTES = app_routes()
PRIVATE = [route for route in ROUTES if route not in PUBLIC]


def filled(path: str) -> str:
    """Any well-formed value will do: the request must fail on the session before the id."""
    return re.sub(r"\{[^}]+\}", str(uuid4()), path)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(ApiSettings(jwt_secret=SecretStr("k" * 40))))


def test_the_public_list_names_real_routes():
    assert set(ROUTES) >= PUBLIC
    assert len(PRIVATE) > 40


@pytest.mark.parametrize(("method", "path"), PRIVATE)
def test_every_other_route_needs_a_session(client: TestClient, method: str, path: str):
    response = client.request(method, filled(path), headers=CSRF, json={})

    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "unauthenticated"


@pytest.mark.parametrize(("method", "path"), [r for r in ROUTES if r[0] in UNSAFE])
def test_every_change_needs_the_csrf_header(client: TestClient, method: str, path: str):
    response = client.request(method, filled(path), json={})

    assert response.status_code == 403, response.text


@pytest.mark.parametrize("path", ["/healthz", "/v1/me", "/v1/connections/x/ask"])
def test_answers_carry_the_security_headers(client: TestClient, path: str):
    response = client.request("GET" if "ask" not in path else "POST", path, headers=CSRF)

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"


def test_interactive_docs_are_off_in_production():
    settings = ApiSettings(
        environment="production",
        jwt_secret=SecretStr("k" * 40),
        database_url=SecretStr("postgresql+psycopg://dbsay_app:x@platform/platform"),
    )
    client = TestClient(create_app(settings))

    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404


def unbounded(schema: dict[str, Any], components: dict[str, Any], where: str) -> Iterator[str]:
    """Places in a request body schema where a string, list or map has no size limit."""
    if "$ref" in schema:
        schema = components[schema["$ref"].rsplit("/", 1)[-1]]
    for key in ("anyOf", "oneOf", "allOf"):
        for part in schema.get(key, []):
            yield from unbounded(part, components, where)
    kind = schema.get("type")
    if kind == "string" and not {"maxLength", "enum", "const"} & schema.keys():
        yield where
    if kind == "array":
        if "maxItems" not in schema:
            yield where
        yield from unbounded(schema.get("items", {}), components, where + "[]")
    if kind == "object":
        extra = schema.get("additionalProperties")
        if isinstance(extra, dict):
            if "maxProperties" not in schema:
                yield where
            yield from unbounded(extra, components, where + "{}")
        for name, part in schema.get("properties", {}).items():
            yield from unbounded(part, components, f"{where}.{name}")


def test_every_request_field_has_a_size_limit():
    # The body limit caps the whole request; this caps each field, so no single value can be
    # 64 KB. Paths and query strings are capped by the server's 16 KB limit on the request line.
    schema = create_app(ApiSettings(jwt_secret=SecretStr("k" * 40))).openapi()
    components = schema["components"]["schemas"]
    found = [
        place
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        for content in operation.get("requestBody", {}).get("content", {}).values()
        for place in unbounded(content["schema"], components, f"{method.upper()} {path}")
    ]

    assert found == []


def test_the_size_check_finds_an_unbounded_field():
    components = {"Body": {"type": "object", "properties": {"note": {"type": "string"}}}}

    assert list(unbounded({"$ref": "#/components/schemas/Body"}, components, "POST /x")) == [
        "POST /x.note"
    ]
