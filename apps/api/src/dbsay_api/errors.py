"""One JSON shape for every error (LLD 15).

    {"error": {"code": "guard_rejected", "message": "...", "details": {}, "trace_id": null}}

SDK errors keep their code and their message, which the SDK has already scrubbed. Anything
unexpected becomes `internal_error` with a fixed message, so no exception text reaches a client.
"""

from http import HTTPStatus
from typing import Any

from dbsay.errors import DbSayError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

STATUS_BY_CODE: dict[str, HTTPStatus] = {
    "config_invalid": HTTPStatus.UNPROCESSABLE_ENTITY,
    "egress_blocked": HTTPStatus.UNPROCESSABLE_ENTITY,
    "connection_failed": HTTPStatus.BAD_GATEWAY,
    "insecure_credentials": HTTPStatus.UNPROCESSABLE_ENTITY,
    "ingestion_incomplete": HTTPStatus.CONFLICT,
    "guard_rejected": HTTPStatus.UNPROCESSABLE_ENTITY,
    "generation_failed": HTTPStatus.BAD_GATEWAY,
    "budget_exceeded": HTTPStatus.TOO_MANY_REQUESTS,
    "llm_unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
    "query_failed": HTTPStatus.UNPROCESSABLE_ENTITY,
    "query_timeout": HTTPStatus.GATEWAY_TIMEOUT,
    "writes_disabled": HTTPStatus.CONFLICT,
    "write_conflict": HTTPStatus.CONFLICT,
    "approval_expired": HTTPStatus.GONE,
    "write_outcome_unknown": HTTPStatus.CONFLICT,
    "decryption_failed": HTTPStatus.INTERNAL_SERVER_ERROR,
    "permission_denied": HTTPStatus.FORBIDDEN,
    "state_store_failed": HTTPStatus.INTERNAL_SERVER_ERROR,
    "not_found": HTTPStatus.NOT_FOUND,
    "unauthenticated": HTTPStatus.UNAUTHORIZED,
    "sign_in_failed": HTTPStatus.BAD_REQUEST,
    "invalid_request": HTTPStatus.UNPROCESSABLE_ENTITY,
    "already_exists": HTTPStatus.CONFLICT,
    "conflict": HTTPStatus.CONFLICT,
    "rate_limited": HTTPStatus.TOO_MANY_REQUESTS,
}


class InvalidRequest(DbSayError):
    """The request is well formed but asks for something that can't be done, such as editing a
    relationship the database declares."""

    code = "invalid_request"


class AlreadyExists(DbSayError):
    """Something with that name is already there, such as a glossary term."""

    code = "already_exists"


CODE_BY_STATUS = {
    HTTPStatus.BAD_REQUEST: "bad_request",
    HTTPStatus.UNAUTHORIZED: "unauthenticated",
    HTTPStatus.FORBIDDEN: "permission_denied",
    HTTPStatus.NOT_FOUND: "not_found",
    HTTPStatus.METHOD_NOT_ALLOWED: "method_not_allowed",
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: "request_too_large",
    HTTPStatus.TOO_MANY_REQUESTS: "rate_limited",
}


def error_body(
    code: str, message: str, details: dict[str, Any] | None = None, trace_id: str | None = None
) -> dict[str, Any]:
    """The body every error response has."""
    return {
        "error": {"code": code, "message": message, "details": details or {}, "trace_id": trace_id}
    }


def _sdk_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, DbSayError)  # noqa: S101 - registered for DbSayError only
    status = STATUS_BY_CODE.get(error.code, HTTPStatus.INTERNAL_SERVER_ERROR)
    details = {"hint": error.hint} if error.hint else {}
    rule = getattr(error, "rule", None)  # which guard check refused a typed statement
    if rule is not None:
        details["rule"] = rule
    trace_id = getattr(error, "trace_id", None)
    retry_after = getattr(error, "retry_after_s", None)
    headers = {"retry-after": str(retry_after)} if retry_after is not None else None
    return JSONResponse(
        error_body(error.code, error.message, details, trace_id),
        status_code=status,
        headers=headers,
    )


def _http_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)  # noqa: S101 - registered for HTTPException only
    status = HTTPStatus(error.status_code)
    code = CODE_BY_STATUS.get(status, status.phrase.lower().replace(" ", "_"))
    message = error.detail if isinstance(error.detail, str) else status.phrase
    return JSONResponse(error_body(code, message), status_code=status, headers=error.headers)


def _validation_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)  # noqa: S101 - registered for it only
    # Only where and what, never the input: a rejected body may hold a connection string.
    problems = [
        {"field": ".".join(str(part) for part in item["loc"]), "problem": item["msg"]}
        for item in error.errors()
    ]
    body = error_body("invalid_request", "the request is not valid", {"problems": problems})
    return JSONResponse(body, status_code=HTTPStatus.UNPROCESSABLE_ENTITY)


def install_error_handlers(app: FastAPI) -> None:
    """Answer expected errors in the one shape. Unexpected ones: `CatchUnexpected`."""
    app.add_exception_handler(DbSayError, _sdk_error)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
