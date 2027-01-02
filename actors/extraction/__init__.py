"""
Extraction sites: extractors mine an asteroid or siphon a gas giant, and either sell what they get themselves or
transports carry it away and sell it on the best sale route. One `Extraction` actor runs every site and the
transports they share, and does every transfer between its ships (no direct handoffs).

`ExtractionState` (kind `extraction`): `sites` (`SiteSpec`, site.py: `waypoint`, `mode` MINE / SIPHON, `extractors`,
`surveyor`, `surveys`, `min_value`, `retiring`, `sale`, `sell_at`), `transports`,
`transports_wanted`, `burn`, `time_value` (HAUL_TIME_VALUE, 2 credits/s, the transports' trips and sale routes),
`min_value_share`. It claims every ship and lends each to its legs, one cyclical actor per ship and cycle
(`legs.py`), spawned with `wait="any"`:
- extractor: init = the trip to the site; task = `ExtractCargo` (actors/extract: extract until one more yield could
  overflow the hold, jettisoning what no market is known to buy or is worth too little) then a GIVE stand-by
  (orbit, wait until emptied). A new cycle starts as soon as one ends.
- surveyor (MINE): init = the trip; task = `SurveyWaypoint` until `surveys` valid surveys are cached; started
  again whenever the stock runs low, so the extractor always has fresh surveys to choose from by value.
- transport: start = a TAKE stand-by at the site (flies there, orbits, waits until the hold is full); task =
  `SellCargo` with `route=True` (actors/sell: markets by price, distance and our own price impact, re-planned per
  trip from the cache) and `jettison_unsold`. A free transport leaves for a site only once the site will fill its
  free hold completely on arrival (`departure.py`): what the site holds now (every
  extractor's hold) plus its active extractors' measured rates x the transport's trip there (BURN where the actor
  may burn, the shorter estimate), capped at what the site's holds can take, less the free room of the transports
  already heading there; or, if the site will be full by then, at once (a site smaller than the transport). Several
  transports may serve one site; the transport with the least room left is filled first.
- sale mode (`site.sale`, `sale.py`, chosen per extractor cycle, so a switch never interrupts a sale): `transport`
  (the default: the flow above), `here` (no transport: the extractor's task is `ExtractCargo` then
  `SellCargo(markets=sell_at, jettison_unsold=True)`, selling its own cargo at the site's markets within
  SELL_HERE_DISTANCE, `nearby.py`, co-located at distance 0; the next cycle flies back and extracts, so the sale
  runs inside the last extraction's cooldown; goods valued at those markets' prices, `sale_values`), `auto` (here,
  or transports once they net AUTO_MARGIN more after their haul) and `best` (manual only: the extractor carries its
  cargo on a sale route). A site set to transports but with none in the actor keeps selling here and asks for one.
  `resolve_sell_at` finds the markets for here / auto (job, AddRole, MoveExtractors, SetSale) or raises
  `NoSaleMarket`. Extractors' sales count as trips (`trips`, `earned`, `max_trips`); departure and sizing skip sites
  not sold by transports (`using`); GIVE stand-bys at such a site are released.
- yield rates (`rates.py`): each ExtractCargo cycle reports its kept units over its extracting seconds; an
  extractor's rate is over its RATE_SAMPLES latest cycles, DEFAULT_RATE (0.02/s, conservative) before any.
- what is kept: goods worth less than the site's `min_value`, else `min_value_share` (DEFAULT_MIN_VALUE_SHARE, 0.35)
  x the best good the site is known to yield (surveys, gases, what its extractors brought), are jettisoned by the
  extractor right after the extraction that brought them (ExtractCargo `min_value`).

Transfers (`transfers.py`, one per step): extractor -> waiting transport. There is no store ship: a site sells
directly or by one or more transports, and kept goods stay with their extractors. An idle transport waits at a site
that no other transport is at or heading to. A transport-mode site next to a market that takes all it yields keeps
it in `sell_at`, and an extractor sells there itself whenever no transport is at the site or due before its hold
fills (`meanwhile.py`); one already waiting full is released to do so. A waiting transport stays until full while
any extractor of its site runs a leg; only then (nothing more will come), or when it is removed or the actor stops,
it goes with what it holds. A waiting transport whose site has nothing to give it moves, keeping its cargo, to a
site whose waiting cargo (not covered by transports on their way) calls for it (`redirect.py`: one per step;
`heading` follows the stand-by's `at`); a site with extractors waiting and no transport coming gets one from a site
without, even one waiting there for a diverted good. The API wants both ships at the same waypoint in orbit (4271):
every stand-by orbits. States saved with store ships load without them: each store sells its cargo once and leaves
(`legacy.py`).
Ships come from params or are borrowed from pools (Dispatcher lending): transports up to
`transports_wanted`, are asked for with `ship_request()`; lent ships go back when the actor ends.

Crash safety as in MultiStepSupplier: legs decide from their holds as last read or as written from a transfer
response; a lost or refused transfer makes both legs read their ships again; a reloaded actor looks at once. A
failed cycle backs its ship off (2, 4, ... 30 min); after MAX_FAILURES in a row the ship is given up, and once every
extractor is, the actor fails (ExtractionError). It runs until cancelled, or winds down after `max_trips` sale trips
or a `stop_extraction` change: no new cycles, every stand-by released, DONE once every leg has ended.

Far sites (beyond the tank from fuel): every leg's trip may carry FUEL in the hold (TravelTo `use_cargo_fuel`, bought
only where the trip needs it) and keeps the escape FUEL there; no leg moves, sells or jettisons FUEL (`keep`). With
the site's `drift`, its extractors and surveyor fly there with only the fuel to DRIFT out where no CRUISE
escape fits (the surveyor has no hold); parked there they need no fuel.

Ships while running (`control.py`, `changes.py`, `leaving.py`): `ExtractionControl`, like MultiShipControl, adds
free ships by role (extractor at a site, a new site made with its mode; transport; surveyor,
replacing the site's one, which retires), removes ships (each
finishes its cycle: a transport waiting to load is released and sells what it holds; then it leaves the actor and
its lease) and moves extractors to another site after their cycle. `leaving`: ship -> its new site, or None.
`reach.py`: `add_ships` / `move_extractors` `drift` (None: found per ship and site from `access.py`; AllocationError
when unreachable). `closing.py`: a site without extractors (none on the way) retires its surveyor and is
dropped once they and the transports heading there are gone; no site left: stopping, DONE. `RemoveSite` /
`remove_site` empties a site. Every
erroneous request raises an `AllocationError` and changes nothing (`moves.py`: MoveExtractors, and SetSale:
`set_sale` switches a site's sale mode). The Dispatcher's AddMembers / RemoveMembers / MoveMembers (HQ
`/operations/{id}/ships*`, `/sites`) call it through the members protocol. `view.py`:
`extraction_view`, for HQ.
`sizing.py`: `transports_needed` per site and in all (state `sizing`, refreshed every RUN step).

`rank.py`: `good_values` (each good's net value per unit hauled from a site), `rank_sites` (MINE by surveys, SIPHON
by gases; with `crafts`, per ship `access.py`: `site_access`, how it gets there and away); `candidates.py`:
`survey_candidates`, `within_reach` (the candidates a surveyor can reach and leave), `quickest_first` (the
quickest to fly to lead the tour); `earnings.py`: `with_earnings`, one extractor's
expected credits per hour per site. Jobs
(`job.py`, `survey_job.py`): `extraction`, `survey_sites`.
"""
from actors.extraction.access import Craft, SiteAccess, craft_of, flight_seconds, fuel_stations, site_access
from actors.extraction.actor import Extraction
from actors.extraction.candidates import DEFAULT_MAX_DISTANCE, survey_candidates, within_reach
from actors.extraction.closing import close_empty_sites, stranded
from actors.extraction.control import ExtractionControl
from actors.extraction.earnings import with_earnings
from actors.extraction.job import extraction_job
from actors.extraction.nearby import SELL_HERE_DISTANCE, market_here, nearby_markets
from actors.extraction.rank import HAUL_TIME_VALUE, SIPHON_GOODS, Hauler, SiteRank, good_values, rank_sites
from actors.extraction.rates import DEFAULT_RATE, rate_of
from actors.extraction.reach import SiteUnreachable
from actors.extraction.relocation import approach_station, station_seconds
from actors.extraction.sell_here import NoSaleMarket, resolve_sell_at, sale_values, site_goods
from actors.extraction.site import SiteSpec
from actors.extraction.stand import SiteRole, SiteStand, SiteStandState
from actors.extraction.state import DEFAULT_MIN_VALUE_SHARE, ExtractionError, ExtractionState, stop_extraction
from actors.extraction.survey_job import survey_blocker, survey_sites_job
from actors.extraction.view import extraction_view

__all__ = [
    "DEFAULT_MIN_VALUE_SHARE", "DEFAULT_RATE", "market_here", "rate_of", "sale_values", "site_goods",
    "with_earnings", "close_empty_sites", "stranded",
    "Craft", "DEFAULT_MAX_DISTANCE", "Extraction", "ExtractionControl", "ExtractionError", "ExtractionState",
    "HAUL_TIME_VALUE", "Hauler", "NoSaleMarket", "SELL_HERE_DISTANCE", "SIPHON_GOODS", "SiteAccess", "SiteRank",
    "SiteRole", "SiteSpec", "SiteStand", "SiteStandState", "craft_of", "extraction_job", "extraction_view",
    "flight_seconds",
    "fuel_stations", "good_values", "nearby_markets", "rank_sites", "resolve_sell_at", "site_access",
    "SiteUnreachable", "approach_station", "station_seconds", "stop_extraction", "survey_blocker", "survey_candidates",
    "survey_sites_job", "within_reach",
]
