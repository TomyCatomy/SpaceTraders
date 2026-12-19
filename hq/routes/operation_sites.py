"""The operation site routes (kinds with sites, i.e. extraction): list, switch who sells, wind a site down."""
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from actors.extraction import SIPHON_GOODS
from hq.deps import COMMAND_ERRORS, Cache, Services, command_response
from hq.errors import HQError
from hq.ledger_query import sold_goods
from hq.operation_bodies import Known, SiteBody
from runtime.control import CommandResult, RemoveExtractionSite, SetExtractionSale

router = APIRouter(prefix="/operations/{operation_id}/sites", tags=["operations"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS}


@router.get("")
def list_sites(hq: Services, cache: Cache, operation: Known) -> list[dict[str, Any]]:
    """The sites of a running operation that has them: ships by role, sale mode, measured rates, and `yields`
    (goods with their share: from the valid cached surveys for MINE, the gases for SIPHON; without surveys the goods
    its ships actually sold per the ledger, source `ledger`; `unknown` if none)."""
    sites = hq.dispatcher.operation_sites(operation["id"])
    if sites is None:
        raise HQError(404, f"operation {operation['id']} has no sites (or is not running)", "no_sites")
    return [{**site, "yields": _yields(hq, cache, site, operation["id"])} for site in sites]


def _yields(hq: Services, cache: Cache, site: dict[str, Any], operation_id: str) -> dict[str, Any]:
    if site["mode"] == "SIPHON":  # no surveys of gas giants exist: the gases are assumed at equal shares
        return {"source": "assumed gases", "goods": {g: round(1 / len(SIPHON_GOODS), 3) for g in SIPHON_GOODS}}
    deposits = [d for v in cache.surveys(waypoint=site["waypoint"], valid_at=hq.clock.now()) for d in v.deposits]
    if not deposits:
        return _sold(cache, site, operation_id)
    return {"source": "valid cached surveys",
            "goods": {g: round(deposits.count(g) / len(deposits), 3) for g in sorted(set(deposits))}}


@router.patch("/{waypoint}", **RESULT)
async def set_site(hq: Services, operation: Known, waypoint: str, body: SiteBody) -> JSONResponse:
    """Change a site live, only the fields given (from each extractor's next cycle): `sale`, who sells its yield by
    default (`transport`, `here`, `auto`: here, or transports once they net 25% more, `best`: manual only,
    discouraged); `goods`, a mode per good (those, or `keep` / `jettison`; null clears it), only the modes available
    for the operation's ships at the site (`available` in the sites view; else 422 `mode_unavailable`, the available
    ones as `fix`); `keep` / `jettison`, lists of the goods with that mode (replacing the old list); `backup`, per kept
    good what happens with no room to keep it (`transport`, `here`, `best`, `jettison`; default the site's sale);
    `prefer_goods`, the surveyor's goods. A site's drift is set when its ships join."""
    try:
        command = SetExtractionSale(actor_id=operation["id"], site=waypoint, **body.model_dump(exclude_unset=True))
    except ValueError as error:
        raise HQError(422, str(error), "nothing_to_set") from error
    return command_response(await hq.dispatcher.execute(command))


@router.delete("/{waypoint}", **RESULT)
async def remove_site(hq: Services, operation: Known, waypoint: str, release: bool = False) -> JSONResponse:
    """Wind a site down: extractors finish their cycle, the store gives its cargo away, then its extractors, store and
    surveyor are held (idle with `release=true`) and the site is gone; an operation without sites ends."""
    command = RemoveExtractionSite(actor_id=operation["id"], site=waypoint, hold=not release)
    return command_response(await hq.dispatcher.execute(command))


def _sold(cache: Cache, site: dict[str, Any], operation_id: str) -> dict[str, Any]:
    """No survey: the goods this site's ships sold (units' shares), else the operation's, per the ledger."""
    ships = [e["ship"] for e in site.get("extractors", [])] + [s for s in (site.get("store"),) if s]
    for source, sold in (("ledger", sold_goods(cache, ships)), ("ledger (whole operation)",
                                                                sold_goods(cache, None, operation_id))):
        total = sum(sold.values())
        if total:
            return {"source": source, "goods": {g: round(u / total, 3) for g, u in sorted(sold.items())}}
    return {"source": "unknown", "goods": {}}
