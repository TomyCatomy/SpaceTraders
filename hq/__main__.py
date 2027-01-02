"""
Run HQ: `python -m hq` from the repository root. Settings come from environment variables (hq/settings.py):
HQ_HOST (default 127.0.0.1), HQ_PORT (8000), HQ_DB (state.db), HQ_CORS_ORIGINS, HQ_INITIAL_POLICY, HQ_ENV_FILE,
HQ_EVENTS_HEARTBEAT, HQ_EVENTS_QUEUE, SPACETRADERS_AGENT_TOKEN (else read from .env). There is no authentication: do
not bind beyond localhost.
"""
import asyncio
import logging
from types import FrameType

import uvicorn
from fastapi import FastAPI

from hq.app import close_event_streams, create_app
from hq.settings import HQSettings

log = logging.getLogger("hq")


class HQServer(uvicorn.Server):
    """uvicorn waits for open responses before it runs the app's shutdown, so the endless `GET /events` streams are
    ended as soon as a shutdown signal arrives."""

    def __init__(self, config: uvicorn.Config, app: FastAPI):
        super().__init__(config)
        self._app = app

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        try:
            asyncio.get_running_loop().call_soon_threadsafe(close_event_streams, self._app)
        except RuntimeError:  # no loop running
            pass
        super().handle_exit(sig, frame)


def main() -> None:
    # warnings and failures, with when and where from (info stays unprinted)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = HQSettings.from_env()
    if settings.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("HQ has no authentication and is bound to %s: anyone who can reach it commands the fleet",
                    settings.host)
    app = create_app(settings=settings)
    # timeout_graceful_shutdown: a backstop for streams that do not end (e.g. a client that stopped reading)
    HQServer(uvicorn.Config(app, host=settings.host, port=settings.port, timeout_graceful_shutdown=5), app).run()


if __name__ == "__main__":
    main()
