"""Every HQ error body has the same fields: `ok` false, `error_kind`, `code`, `error`, `fix`, `blocked_by` (and
`detail`, FastAPI's own, kept for clients that read it). Routes raise `HQError` with their own `code`; any other
`HTTPException` or request validation failure gets a code from its status."""
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from runtime.control import ErrorKind, Fix

_KIND = {404: ErrorKind.NOT_FOUND, 409: ErrorKind.CONFLICT, 422: ErrorKind.INVALID, 503: ErrorKind.UNAVAILABLE,
         501: ErrorKind.UNSUPPORTED}
_CODE = {404: "not_found", 409: "conflict", 422: "bad_params", 503: "unavailable", 501: "unsupported"}


class HQError(HTTPException):
    """An HTTP error with a stable `code` and the requests (`fix`) that would resolve it."""

    def __init__(self, status_code: int, detail: str, code: str, fix: list[Fix] | None = None,
                 blocked_by: list[str] | None = None) -> None:
        super().__init__(status_code, detail)
        self.code, self.fix, self.blocked_by = code, fix or [], blocked_by or []


def body(status_code: int, detail: Any, code: str | None = None, fix: list[Fix] | None = None,
         blocked_by: list[str] | None = None) -> dict[str, Any]:
    kind = _KIND.get(status_code)
    return {"ok": False, "error_kind": kind.value if kind else None, "code": code or _CODE.get(status_code, "error"),
            "error": detail if isinstance(detail, str) else "invalid request",
            "fix": [f.model_dump() for f in fix or []],
            "blocked_by": blocked_by or [], "detail": detail}


def install(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        sent = body(error.status_code, error.detail, getattr(error, "code", None), getattr(error, "fix", None),
                    getattr(error, "blocked_by", None))
        return JSONResponse(sent, status_code=error.status_code, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        sent = body(422, jsonable(error.errors()), "bad_params")
        sent["error"] = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())
        return JSONResponse(sent, status_code=422)


def jsonable(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: (v if k != "ctx" else {a: str(b) for a, b in v.items()}) for k, v in e.items() if k != "input"}
            for e in errors]
