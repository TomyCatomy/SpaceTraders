"""
Run HQ: `python -m hq` from the repository root. Settings come from environment variables (hq/settings.py):
HQ_HOST (default 127.0.0.1), HQ_PORT (8000), HQ_DB (state.db), HQ_CORS_ORIGINS, HQ_INITIAL_POLICY, HQ_ENV_FILE,
SPACETRADERS_AGENT_TOKEN (else read from .env). There is no authentication: do not bind beyond localhost.
"""
import logging

import uvicorn

from hq.app import create_app
from hq.settings import HQSettings

log = logging.getLogger("hq")


def main() -> None:
    settings = HQSettings.from_env()
    if settings.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("HQ has no authentication and is bound to %s: anyone who can reach it commands the fleet",
                    settings.host)
    uvicorn.run(create_app(settings=settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
