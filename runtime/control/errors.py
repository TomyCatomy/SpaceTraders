"""Uniform refusals: every `ok=False` result has a `code` (stable, for programs), an `error` (for people), `fix`
(requests that would resolve it) and `blocked_by` (what is in the way). Exceptions carry their own `code`,
`blocked_by` and `fix` as attributes; `failure` reads them, so the codes live next to the errors that raise them."""
from typing import Any

from pydantic import ValidationError

from runtime.control.commands import CommandResult, ErrorKind, Fix
from runtime.leases import SHIP_PREFIX, LeaseConflict


def request(label: str, method: str, path: str, body: Any = None) -> Fix:
    return Fix(label=label, method=method, path=path, body=body)


def code_of(error: BaseException) -> str:
    """The error's own `code`, else a name for its type: bad_params (a model or value does not validate),
    ship_in_operation / resource_held (a lease), unknown_actor, invalid_request."""
    code = getattr(error, "code", None)
    if code:
        return code
    if isinstance(error, LeaseConflict):
        return "ship_in_operation" if (error.resource or "").startswith(SHIP_PREFIX) else "resource_held"
    if isinstance(error, ValidationError):
        return "bad_params"
    return "unknown_actor" if isinstance(error, KeyError) else "invalid_request"


def failure(error: BaseException | str, kind: ErrorKind, *, code: str | None = None, text: str | None = None,
            fix: list[Fix] | None = None, blocked_by: list[str] | None = None, **fields: Any) -> CommandResult:
    """A failed `CommandResult`. `error` is an exception (text "<Type>: message", code and extras from it) or a
    plain message (then `code` is required); explicit arguments win over the exception's."""
    if isinstance(error, str):
        return CommandResult(ok=False, error=text or error, error_kind=kind, code=code or "invalid_request",
                             fix=fix or [], blocked_by=blocked_by or [], **fields)
    held = getattr(error, "holder", None)
    return CommandResult(
        ok=False, error=text or f"{type(error).__name__}: {error}", error_kind=kind, code=code or code_of(error),
        fix=fix if fix is not None else list(getattr(error, "fix", None) or []),
        blocked_by=blocked_by if blocked_by is not None else list(getattr(error, "blocked_by", None) or
                                                                  ([held] if held else [])), **fields)
