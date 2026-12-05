from typing import Any

from httpx import HTTPStatusError, Response


class ApiError(HTTPStatusError):
    """An error response from the SpaceTraders API.

    The API answers errors with ``{"error": {"code", "message", "data", "requestId"}}``. ``code`` is a game error
    code (see ``Server.get_error_codes``), not the HTTP status, which is in ``status_code``.
    It subclasses ``httpx.HTTPStatusError``, so ``except HTTPStatusError`` still catches it.
    """

    def __init__(self, response: Response, code: int | None, message: str, data: Any = None,
                 request_id: str | None = None):
        super().__init__(f"{response.status_code} {code}: {message}", request=response.request, response=response)
        self.status_code = response.status_code
        self.code = code
        self.message = message
        self.data = data
        self.request_id = request_id

    @classmethod
    def from_response(cls, response: Response) -> "ApiError":
        try:
            error = response.json().get("error") or {}
        except (ValueError, AttributeError):
            error = {}
        return cls(response, error.get("code"), error.get("message") or response.reason_phrase,
                   error.get("data"), error.get("requestId"))
