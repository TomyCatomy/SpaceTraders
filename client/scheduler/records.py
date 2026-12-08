"""What the scheduler tells its observers about each request it sent (`RequestRecord`), and endpoint templates."""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

# A path segment after one of these is a symbol or id: /my/ships/X/navigate -> /my/ships/{ship}/navigate.
_ID_AFTER = {"ships": "{ship}", "contracts": "{contract}", "systems": "{system}", "waypoints": "{waypoint}",
             "agents": "{agent}", "factions": "{faction}"}
_API_PREFIX = "/v2"


@dataclass(frozen=True)
class RequestRecord:
    """One attempt sent to the API (a 429 that is retried is one record, its retry another)."""
    at: datetime  # when it was sent
    method: str  # "GET", "POST", ...; "" if the description did not name one
    endpoint: str  # the path template, e.g. /systems/{system}/waypoints/{waypoint}/market
    priority: int  # the request_priority of the caller (also on a 429 retry, which is sent ahead of everything)
    source: str | None  # the request_source of the caller (the top-level actor's kind), None outside actors
    status: int | None  # the HTTP status; None when sending raised (network error, timeout)
    latency: float  # seconds from sending to the response (or the error)
    queue_wait: float  # seconds queued in the scheduler before this attempt was sent


class RequestObserver(Protocol):
    """Called synchronously once per sent attempt; it must be cheap and must not raise (errors are logged)."""

    def __call__(self, record: RequestRecord) -> None: ...


def endpoint_template(path: str) -> str:
    """The path with symbols and ids replaced by placeholders, and without the `/v2` API prefix."""
    path = path.split("?", 1)[0]
    if path.startswith(_API_PREFIX + "/") or path == _API_PREFIX:
        path = path[len(_API_PREFIX):]
    segments = [s for s in path.split("/") if s]
    out = [_ID_AFTER.get(prev, seg) for prev, seg in zip([""] + segments, segments)]
    return "/" + "/".join(out)


def split_description(description: str) -> tuple[str, str]:
    """"GET /my/ships" -> ("GET", "/my/ships"); a description without a method -> ("", description)."""
    method, _, path = description.partition(" ")
    if path and method.isalpha() and method.isupper():
        return method, path
    return "", description
