from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from dbsay.errors import ConfigError, GuardRejected, InsecureCredentials
from dbsay_api.app import create_app
from dbsay_api.settings import ApiSettings
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

PLANTED_DSN = "postgresql://dbsay_read:hunter2@db.internal/pagila"


@dataclass
class Check:
    name: str
    ok: bool

    def ready(self) -> bool:
        return self.ok


class Body(BaseModel):
    question: str


def build(**settings: object) -> FastAPI:
    app = create_app(ApiSettings.model_validate(settings))

    @app.get("/boom/guard")
    def guard() -> None:
        raise GuardRejected("unknown table, or not permitted: hr.staff")

    @app.get("/boom/credentials")
    def credentials() -> None:
        raise InsecureCredentials("the read credential can write", hint="REVOKE ...")

    @app.get("/boom/unexpected")
    def unexpected() -> None:
        raise RuntimeError(f"could not connect to {PLANTED_DSN}")

    @app.post("/echo")
    def echo(body: Body) -> dict[str, str]:
        return {"question": body.question}

    return app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(build(), raise_server_exceptions=False) as test_client:
        yield test_client


def test_healthz_answers(client: TestClient):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_lists_its_checks():
    app = create_app(ApiSettings(), readiness=[Check("platform_db", True), Check("redis", True)])

    response = TestClient(app).get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"platform_db": "ok", "redis": "ok"}}


def test_readyz_fails_when_a_check_fails():
    app = create_app(ApiSettings(), readiness=[Check("platform_db", True), Check("redis", False)])

    response = TestClient(app).get("/readyz")

    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "not_ready"
    assert error["details"]["checks"] == {"platform_db": "ok", "redis": "failing"}


def test_an_sdk_error_keeps_its_code_and_message(client: TestClient):
    response = client.get("/boom/guard")

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "guard_rejected",
            "message": "unknown table, or not permitted: hr.staff",
            "details": {},
            "trace_id": None,
        }
    }


def test_an_sdk_hint_goes_in_the_details(client: TestClient):
    response = client.get("/boom/credentials")

    assert response.json()["error"]["details"] == {"hint": "REVOKE ..."}


def test_an_unexpected_error_says_nothing_about_itself(caplog: pytest.LogCaptureFixture):
    # raise_server_exceptions stays on: the error must stop here, not reach the server's log.
    with TestClient(build()) as strict:
        response = strict.get("/boom/unexpected")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "hunter2" not in response.text
    assert "hunter2" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_an_unknown_route_uses_the_error_shape(client: TestClient):
    response = client.get("/v1/nothing-here")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_a_bad_body_names_the_field_but_not_the_value(client: TestClient):
    response = client.post(
        "/echo",
        json={"question": 42, "read_dsn": PLANTED_DSN},
        headers={"x-requested-with": "dbsay"},
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["details"]["problems"][0]["field"] == "body.question"
    assert "hunter2" not in response.text


def test_a_declared_large_body_is_refused():
    with TestClient(build(max_body_bytes=100)) as small:
        response = small.post("/echo", json={"question": "x" * 200})

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"


def test_a_large_body_without_a_length_is_refused():
    def chunks() -> Iterator[bytes]:
        yield b'{"question": "'
        yield b"x" * 200
        yield b'"}'

    with TestClient(build(max_body_bytes=100)) as small:
        response = small.post(
            "/echo", content=chunks(), headers={"content-type": "application/json"}
        )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"


def test_a_safe_request_id_is_kept(client: TestClient):
    response = client.get("/healthz", headers={"x-request-id": "web-1234"})

    assert response.headers["x-request-id"] == "web-1234"


@pytest.mark.parametrize("given", ["", "a\nb", "x" * 65, "id with spaces"])
def test_an_unsafe_request_id_is_replaced(client: TestClient, given: str):
    response = client.get("/healthz", headers={"x-request-id": given})

    assert response.headers["x-request-id"] != given
    assert len(response.headers["x-request-id"]) == 36


def test_errors_carry_the_request_id_header(client: TestClient):
    assert "x-request-id" in client.get("/boom/guard").headers


def test_the_openapi_schema_is_served(client: TestClient):
    schema = client.get("/openapi.json").json()

    assert "/healthz" in schema["paths"]


def test_cors_allows_only_the_listed_origins():
    client = TestClient(create_app(ApiSettings(cors_origins=("http://localhost:3000",))))
    allowed = client.options(
        "/healthz",
        headers={"origin": "http://localhost:3000", "access-control-request-method": "GET"},
    )
    refused = client.options(
        "/healthz",
        headers={"origin": "https://evil.example", "access-control-request-method": "GET"},
    )

    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "access-control-allow-origin" not in refused.headers


def test_settings_come_from_the_environment():
    settings = ApiSettings.from_environment(
        {
            "DBSAY_API_MAX_BODY_BYTES": "1000",
            "DBSAY_API_CORS_ORIGINS": "https://a.example, https://b.example",
        }
    )

    assert settings.max_body_bytes == 1000
    assert settings.cors_origins == ("https://a.example", "https://b.example")


def test_the_redis_url_stays_out_of_repr():
    url = "redis://:queue-password@127.0.0.1:56379/0"  # gitleaks:allow
    settings = ApiSettings.from_environment({"DBSAY_API_REDIS_URL": url})

    assert settings.redis_url is not None
    assert settings.redis_url.get_secret_value() == url
    assert "queue-password" not in repr(settings)


def test_egress_settings_come_from_the_environment():
    settings = ApiSettings.from_environment(
        {"DBSAY_API_EGRESS_ALLOW_CIDRS": "10.0.0.0/8", "DBSAY_API_EGRESS_REQUIRE_TLS": "false"}
    )

    assert settings.egress().allow_cidrs == ("10.0.0.0/8",)
    assert settings.egress().require_tls is False
    assert ApiSettings().egress().require_tls is True


def test_wrong_settings_are_named_without_their_values():
    with pytest.raises(ConfigError, match="DBSAY_API_MAX_BODY_BYTES") as raised:
        ApiSettings.from_environment({"DBSAY_API_MAX_BODY_BYTES": "lots"})

    assert "lots" not in raised.value.message
