"""Handing a ship over: what a bought ship is for (`Then`), and where it went (`Handed`). Answered by the dispatcher."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class HandJob(BaseModel):
    """Start job kind `job` (the dispatcher's JOBS registry) on the ship, with `params`, as a top-level actor."""
    model_config = ConfigDict(extra="forbid")
    job: str
    params: dict[str, Any] = {}


class HandHold(BaseModel):
    """Hold the ship for the operator (the dispatcher's `held`)."""
    model_config = ConfigDict(extra="forbid")
    hold: Literal[True]


class HandActor(BaseModel):
    """Add the ship to running actor `actor`: a pool (no role) or an extraction (`role`, with `site` / `mode`)."""
    model_config = ConfigDict(extra="forbid")
    actor: str
    role: Literal["extractor", "transport", "store", "surveyor"] | None = None
    site: str | None = None
    mode: Literal["MINE", "SIPHON"] | None = None


Then = HandJob | HandHold | HandActor


class Handed(BaseModel):
    """Where a handed-over ship went: a job, a pool or an extraction (`actor_id`), or held (with the `reason` when it
    was meant to go elsewhere)."""
    to: Literal["job", "pool", "extraction", "held"]
    actor_id: str | None = None
    job: str | None = None
    reason: str | None = None


class ShipHandover(BaseModel):
    """A ship its top-level node holds only until someone hands it over as `then` says; `info` is the ship as last
    seen (the dispatcher's ShipInfo as JSON)."""
    ship: str
    then: Then
    info: dict[str, Any]
