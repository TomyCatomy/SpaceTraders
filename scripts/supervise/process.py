"""One supervised process: started with its output in a log, ended on request, and started again after a pause that
doubles while it keeps ending quickly."""
import asyncio
import os
import signal
import subprocess
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parents[2]
BACKOFF, MOST_BACKOFF = 5.0, 300.0
SETTLED = 600.0  # a run this long starts the pauses over
STOP_GRACE = 60.0


class Handle(Protocol):
    pid: int

    def poll(self) -> int | None: ...

    def send_signal(self, sig: int) -> None: ...


Spawn = Callable[[list[str], dict[str, str], Path], Handle]


def spawn(argv: list[str], env: dict[str, str], log: Path) -> Handle:
    """In its own session: a terminal's Ctrl-C reaches the supervisor only, which then ends them in order."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        return subprocess.Popen(argv, cwd=ROOT, env={**os.environ, **env}, stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True)


class Child:
    def __init__(self, name: str, argv: list[str], env: dict[str, str], log: Path, start: Spawn = spawn):
        self.name, self.argv, self.env, self.log, self._spawn = name, argv, env, log, start
        self.handle: Handle | None = None
        self.started_at: datetime | None = None
        self.not_before: datetime | None = None
        self.failures = 0

    def start(self, now: datetime) -> bool:
        """Start it unless it runs or its pause is not over; True if started."""
        if self.handle is not None or (self.not_before is not None and now < self.not_before):
            return False
        self.handle, self.started_at = self._spawn(self.argv, self.env, self.log), now
        return True

    def ended(self, now: datetime) -> int | None:
        """The exit code once it ended (then `start` may start it again, after its pause)."""
        code = None if self.handle is None else self.handle.poll()
        if code is not None:
            ran = (now - self.started_at).total_seconds()
            self.failures = 1 if ran >= SETTLED else self.failures + 1
            self.not_before = now + timedelta(seconds=min(MOST_BACKOFF, BACKOFF * 2 ** (self.failures - 1)))
            self.handle = None
        return code

    async def stop(self, sleep=asyncio.sleep) -> None:
        if self.handle is None:
            return
        await terminate(self.handle.poll, self.handle.send_signal, sleep)
        self.handle = None


async def terminate(poll: Callable[[], int | None], send: Callable[[int], None], sleep=asyncio.sleep) -> None:
    """SIGTERM, and SIGKILL if it is still there after STOP_GRACE."""
    send(signal.SIGTERM)
    for _ in range(int(STOP_GRACE)):
        if poll() is not None:
            return
        await sleep(1.0)
    send(signal.SIGKILL)
    while poll() is None:
        await sleep(0.1)


def command_line(pid: int) -> list[str] | None:
    """A live process's arguments (Linux); None if there is none."""
    try:
        return [a.decode() for a in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if a] or None
    except OSError:
        return None


async def end_orphan(pid: int, argv: list[str], sleep=asyncio.sleep) -> bool:
    """End what an earlier supervisor left running, only if it is still that very command."""
    if command_line(pid) != argv:
        return False

    def poll() -> int | None:
        return None if command_line(pid) == argv else 0

    def send(sig: int) -> None:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass
    await terminate(poll, send, sleep)
    return True
