"""GET /events: actor changes as Server-Sent Events (hq/sse.py)."""
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import StreamingResponse

from hq.deps import Services, Settings
from hq.sse import EventQuery, SseStream

router = APIRouter()


@router.get("/events", response_class=StreamingResponse, tags=["events"], responses={200: {
    "content": {"text/event-stream": {}}, "description": "Server-Sent Events: snapshot, then RuntimeEvents"}})
async def events(hq: Services, settings: Settings, query: Annotated[EventQuery, Depends()],
                 last_event_id: Annotated[str | None, Header()] = None) -> StreamingResponse:
    """
    Actor changes as Server-Sent Events, instead of polling GET /actors. Each message has `event:` (the event
    type, e.g. `actor.step`), `id:` (`<epoch>-<seq>`, monotonic) and `data:` (one JSON object: `RuntimeEvent`;
    its whole `state` only with `include_state=true`). Types: `snapshot` (`EventsSnapshot`), `actor.started`,
    `actor.step`, `actor.paused`, `actor.resumed`, `actor.cancelled`, `actor.updated`, `actor.finished`,
    `dispatcher.job_started`, `dispatcher.ship_backoff`, `dispatcher.ship_held`, `lagged`.

    On connect: a `snapshot` of the running actors (unless `snapshot=false`); or, with a `Last-Event-ID` header
    from this process that is still in the recent history, the events missed since then. A client that falls
    behind gets `lagged` (some events were dropped) followed by a fresh `snapshot`. Idle streams get a `:`
    comment every HQ_EVENTS_HEARTBEAT seconds. Filters apply to events and snapshots alike.
    """
    if hq.events is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no event bus configured")
    stream = SseStream(hq.events, hq.dispatcher, query, settings.events_queue_size, settings.events_heartbeat_seconds)
    return StreamingResponse(stream.messages(last_event_id), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
