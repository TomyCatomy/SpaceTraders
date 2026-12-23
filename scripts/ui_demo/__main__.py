"""`python -m scripts.ui_demo [--port N]`: serve the demo HQ on 127.0.0.1."""
import argparse
import logging

import uvicorn

from hq.__main__ import HQServer
from hq.app import create_app
from hq.settings import HQSettings
from scripts.ui_demo import demo_services


def main() -> None:
    parser = argparse.ArgumentParser(description="HQ over a fake game, for the web UI")
    parser.add_argument("--port", type=int, default=8011)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = create_app(services=demo_services, settings=HQSettings())
    config = uvicorn.Config(app, host="127.0.0.1", port=args.port, timeout_graceful_shutdown=5)
    HQServer(config, app).run()


if __name__ == "__main__":
    main()
