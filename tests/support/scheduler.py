"""Shared helpers of the scheduler tests."""
import httpx

from runtime.clock import FakeClock


def recorder(clock: FakeClock, log: list, responses: dict | None = None):
    """A `send` factory that records (label, time) and returns 200 unless `responses` overrides by attempt."""
    attempts: dict[str, int] = {}

    def make(label: str):
        async def send() -> httpx.Response:
            n = attempts.get(label, 0)
            attempts[label] = n + 1
            log.append((label, clock.now()))
            status, headers = (responses or {}).get((label, n), (200, {}))
            return httpx.Response(status, headers=headers)

        return send

    return make
