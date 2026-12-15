"""The dispatcher routes: policy, jobs, rescan, ships and leases."""
from typing import Any

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from actors.dispatcher import DispatcherPolicy
from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.schemas import (
    Accepted,
    DispatcherShip,
    JobView,
    LeaseView,
    ShipView,
)
from runtime.control import CommandResult, SetPolicy

router = APIRouter()


@router.get("/policy", response_model=DispatcherPolicy, tags=["dispatcher"])
def get_policy(hq: Services) -> dict[str, Any]:
    return hq.dispatcher.policy()


@router.put("/policy", response_model=CommandResult, tags=["dispatcher"], responses=COMMAND_ERRORS)
async def set_policy(hq: Services, policy: DispatcherPolicy) -> JSONResponse:
    """Replace the whole policy (SetPolicy): saved, then the dispatcher rescans at once. An alias until step 9: use
    `/automation/rules` to edit the rules one by one (the old rule form `job`/`roles`/`frames`/`ships` still works)."""
    return command_response(await hq.dispatcher.execute(SetPolicy(policy=policy.model_dump(mode="json"))))


@router.get("/jobs", response_model=list[JobView], tags=["dispatcher"])
def list_jobs(hq: Services) -> list[dict[str, str]]:
    """The job kinds a policy rule may name."""
    return hq.dispatcher.jobs()


@router.post("/dispatcher/rescan", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted,
          tags=["dispatcher"])
def rescan(hq: Services) -> Accepted:
    """Scan the ships now instead of at the next event or rescan time (e.g. after buying a ship)."""
    hq.dispatcher.rescan()
    return Accepted()


@router.get("/ships", response_model=list[ShipView], tags=["dispatcher"])
def list_ships(hq: Services) -> list[ShipView]:
    """Every ship the dispatcher scanned or the cache holds: the dispatcher's view joined with the cached Ship."""
    scanned = {s["symbol"]: DispatcherShip.model_validate(s) for s in hq.dispatcher.ships()}
    cached = {c.value.symbol: c for c in hq.cache.ships()} if hq.cache is not None else {}
    return [ShipView(symbol=symbol, dispatcher=scanned.get(symbol),
                     cached=cached[symbol].value if symbol in cached else None,
                     cached_at=cached[symbol].fetched_at if symbol in cached else None)
            for symbol in sorted(scanned.keys() | cached.keys())]


@router.get("/leases", response_model=list[LeaseView], tags=["dispatcher"])
def list_leases(hq: Services) -> list[dict[str, Any]]:
    """Every held resource with its actor, joined with the cache's copy of the ship."""
    return hq.dispatcher.leases()
