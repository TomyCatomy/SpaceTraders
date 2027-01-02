"""What HQ answered to a command."""
from enum import StrEnum

from pydantic import BaseModel


class ErrorKind(StrEnum):
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"  # also: the reply was lost, so it is not known whether the command ran
    UNSUPPORTED = "unsupported"


class Result(BaseModel):
    ok: bool
    error: str | None = None
    error_kind: str | None = None
    actor_id: str | None = None  # what the command started, where HQ says
