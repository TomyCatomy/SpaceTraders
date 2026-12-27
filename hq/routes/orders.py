"""Ship orders: buy ships and hand each one to its user the moment it is bought, and list the orders."""
from typing import Any

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.order_schemas import OrderView
from runtime.control import BuyShipsOrder, CommandResult

router = APIRouter(tags=["orders"])


@router.post("/ships/buy", status_code=status.HTTP_201_CREATED, response_model=CommandResult,
             responses=COMMAND_ERRORS)
async def buy_ships(hq: Services, body: BuyShipsOrder) -> JSONResponse:
    """
    Order `count` ships of `ship_type` (a BuyShips actor; its id is `actor_id`). Without `shipyard` and `system` they
    are bought at the cheapest known yard in any system (jumping there); `delivery: true` adds the trips (fuel,
    jumps, ship time at `time_value`) to `deliver_to` or `then`'s place to the price. `then` says what each is for, and
    the ship goes there the moment it is bought, never idle for the dispatcher in between: `{"job": kind, "params":
    {...}}` starts a job on it, `{"hold": true}` holds it, `{"actor": id}` adds it to a running pool and `{"actor": id,
    "role": "transport"}` (or extractor / store / surveyor with `site`) to a running extraction. One entry for every
    ship, or a list of `count` entries in purchase order. `then` is checked first (404 unknown actor, 409 an actor
    that has ended or takes no ships, 422 unknown job kind or bad role); 409 also while another order runs. If a
    receiver has ended by the time its ship is bought, the ship is held and `handed.reason` says why.
    """
    return command_response(await hq.dispatcher.execute(body), status.HTTP_201_CREATED)


@router.get("/ships/orders", response_model=list[OrderView])
async def list_orders(hq: Services, finished: bool = False) -> list[dict[str, Any]]:
    """The running ship orders (also `buy_ships` jobs), each bought ship with what it was handed to; `finished=true`
    adds the finished orders."""
    return hq.dispatcher.orders(finished)
