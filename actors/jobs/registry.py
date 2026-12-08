"""The job registry: job kind -> state factory."""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from actors.jobs.context import JobContext, ShipInfo
from runtime.state import BaseState

# (ship, params) -> state | None, or with `wants_context=True` (ship, params, JobContext) -> state | None
JobFactory = Callable[..., BaseState | None]


@dataclass(frozen=True)
class Job:
    name: str
    factory: JobFactory
    description: str = ""
    wants_context: bool = False  # call the factory with a JobContext as third argument

    def build(self, ship: ShipInfo, params: dict[str, Any], context: JobContext | None = None) -> BaseState | None:
        """Run the factory. A `wants_context` factory needs `context`; it gets an empty one (no cache) without."""
        if not self.wants_context:
            return self.factory(ship, params)
        if context is None:
            context = JobContext(now=datetime.now(timezone.utc))
        return self.factory(ship, params, context)


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def register(self, name: str, factory: JobFactory, description: str = "", *, wants_context: bool = False) -> Job:
        existing = self._jobs.get(name)
        if existing is not None and existing.factory.__qualname__ != factory.__qualname__:
            raise ValueError(f"job kind {name!r} already registered by {existing.factory.__qualname__}")
        self._jobs[name] = Job(name, factory, description, wants_context)
        return self._jobs[name]

    def get(self, name: str) -> Job:
        try:
            return self._jobs[name]
        except KeyError:
            raise LookupError(f"unknown job kind {name!r}; is the module registering it imported?") from None

    def __contains__(self, name: str) -> bool:
        return name in self._jobs

    def describe(self) -> list[dict[str, str]]:
        """Every registered job kind, JSON-ready (for a front end listing what a policy may use)."""
        return [{"name": job.name, "description": job.description} for job in self._jobs.values()]


JOBS = JobRegistry()  # the process-wide registry the dispatcher uses
