"""GET /overview: the first screen."""
from typing import Any

from fastapi import APIRouter

from hq.deps import Services
from hq.overview import compose
from hq.overview_schemas import Overview

router = APIRouter(tags=["overview"])


@router.get("/overview", response_model=Overview)
async def get_overview(hq: Services) -> dict[str, Any]:
    """Credits and net credits per hour (the ledger), the ships by state, the running operations with their net over
    the last hour, and `attention`: stalled operations, idle ships, automation switched off, recent failures and
    operations waiting more than 30 minutes, each with the requests that deal with it. Pure composition of the other
    views; purchases, opportunities, rules and targets join it with the later steps of docs/design/operations.md."""
    return compose(hq)
