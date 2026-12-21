"""`python -m mcp_server [--http] [--host H] [--port P]`: stdio by default; streamable HTTP with `--http`."""
import argparse
import os

from mcp_server.client import HQClient
from mcp_server.server import create_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="MCP server for SpaceTraders HQ (HQ_URL: where HQ listens).")
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    parser.add_argument("--host", default=os.environ.get("MCP_HOST", "127.0.0.1"),
                        help="HTTP bind address (default 127.0.0.1; HQ has no auth, keep it local)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("MCP_PORT", "8765")))
    args = parser.parse_args(argv)
    server = create_server(HQClient.from_env())
    if args.http:
        server.run("streamable-http", host=args.host, port=args.port)
    else:
        server.run()


if __name__ == "__main__":
    main()
