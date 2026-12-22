"""The transports of the crash-replay runs: the one that crashes, and the uninterrupted run's that watches the
server."""
import httpx

from harness.fake_server import FakeServer
from harness.sampling import Mode


class Crash(BaseException):
    pass


class CrashingTransport(httpx.AsyncBaseTransport):
    def __init__(self, server: FakeServer, crash_at: int | None = None, mode: Mode = "before"):
        self.server = server
        self.crash_at = crash_at
        self.mode = mode
        self.count = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        index = self.count
        self.count += 1
        if index == self.crash_at and self.mode == "before":
            raise Crash(f"crash before request {index}")
        response = self.server.handle(request)
        if index == self.crash_at and self.mode == "after":
            raise Crash(f"crash after request {index}")
        return response


def fingerprint(server: FakeServer) -> str | None:
    """Everything the server holds, the log of calls aside. None with a hook (`on_request`, a replaced method): it may
    keep state of its own that cannot be seen."""
    if server.on_request is not None or any(callable(v) for k, v in vars(server).items() if k != "clock"):
        return None
    return repr({k: v for k, v in vars(server).items() if k != "calls"})


class ReferenceTransport(CrashingTransport):
    """The uninterrupted run's transport: notes which requests left the server unchanged."""

    def __init__(self, server: FakeServer):
        super().__init__(server)
        self.unchanged: set[int] = set()
        self.visible = True  # all the server's state could be seen, at every request: it can be copied

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        index, before = self.count, fingerprint(self.server)
        response = await super().handle_async_request(request)
        self.visible = self.visible and before is not None
        if request.method == "GET" and before is not None and before == fingerprint(self.server):
            self.unchanged.add(index)
        return response
