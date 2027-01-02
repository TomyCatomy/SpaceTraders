"""One hauler at a time: the lock and the report's writes keep two from hauling, and HQ's plain-text crash answers
end nothing."""
import asyncio
from datetime import UTC, datetime

import httpx

from scripts.common.api import ErrorKind, HqClient, StopOperation
from scripts.common.haul import HaulConfig, HaulService
from scripts.common.haul.service import lock


class Hq:
    """No freighters: a tick only lists the ships and writes the report."""
    looks = 0

    async def ships(self):
        self.looks += 1
        return []

    async def remove_budget(self, name):
        pass


def _service(hq, path, on_sleep=lambda: None, cfg=HaulConfig()) -> HaulService:
    async def sleep(seconds):
        on_sleep()
        await asyncio.sleep(0.001)

    return HaulService(hq, path, lambda: cfg, lambda: datetime.now(UTC), sleep, quiet=1.0)


async def _ran(service: HaulService, ticks: int = 50) -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(service.run(stop))
    await asyncio.sleep(ticks * 0.001)
    stop.set()
    await task


async def test_it_stands_by_while_another_process_holds_the_lock(tmp_path):
    hq, path = Hq(), tmp_path / "haul.json"
    with lock(path):
        await _ran(_service(hq, path))
    assert hq.looks == 0


async def test_it_stands_by_while_another_hauler_writes_the_report_and_takes_over_after(tmp_path):
    hq, path, writes = Hq(), tmp_path / "haul.json", [3]
    path.write_text('{"started_at": "2026-01-01T00:00:00Z"}')

    def other() -> None:  # a hauler that takes no lock, for a while
        if writes[0]:
            writes[0] -= 1
            path.write_text(path.read_text() + " ")
        assert not (writes[0] and hq.looks)

    await _ran(_service(hq, path, other), ticks=100)
    assert hq.looks > 0


async def test_switched_off_with_nothing_held_it_ends(tmp_path):
    service = _service(Hq(), tmp_path / "haul.json", cfg=HaulConfig(enabled=False))
    await asyncio.wait_for(service.run(asyncio.Event()), 5)


async def test_a_command_hq_answers_in_plain_text_is_a_failure_not_a_crash():
    transport = httpx.MockTransport(lambda request: httpx.Response(500, text="Internal Server Error"))
    hq = HqClient("http://hq", transport)
    result = await hq.execute(StopOperation(operation_id="x"))
    await hq.close()
    assert not result.ok and result.error_kind == ErrorKind.UNAVAILABLE and "500" in result.error
