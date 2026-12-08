"""
Extraction sites: extractors mine an asteroid or siphon a gas giant, a parked store ship buffers the yield at the
site, and transports carry it away and sell it on the best sale route. One `Extraction` actor runs every site and
the transports they share, and does every transfer between its ships (no direct handoffs).

`ExtractionState` (kind `extraction`): `sites` (`SiteSpec`: `waypoint`, `mode` MINE / SIPHON, `extractors`,
`store`, `surveyor`, `surveys`), `transports`, `transports_wanted`, `burn`, `time_value` (HAUL_TIME_VALUE, 2
credits/s, the transports' trips and sale routes). It claims every ship and lends each to its legs, one cyclical
actor per ship and cycle (`legs.py`), spawned with `wait="any"`:
- extractor: init = the trip to the site; task = `ExtractCargo` (actors/extract: extract until one more yield could
  overflow the hold, jettisoning only what no market is known to buy) then a GIVE stand-by (orbit, wait until
  emptied). A new cycle starts as soon as one ends.
- store: init = the trip; task = a STORE stand-by in orbit there until released (never, while the site runs).
- surveyor (MINE): init = the trip; task = `SurveyWaypoint` until `surveys` valid surveys are cached; started
  again whenever the stock runs low, so the extractor always has fresh surveys to choose from by value.
- transport: start = a TAKE stand-by at the site (flies there, orbits, waits until the hold is full); task =
  `SellCargo` with `route=True` (actors/sell: markets by price, distance and our own price impact, re-planned per
  trip from the cache) and `jettison_unsold`. Started only when a site's store holds enough to fill the transport's
  free hold, or is nearly full (`dispatch.py`); several transports and sites share the same pool of transports, the
  fullest unserved site first, so one transport can serve both a mining and a siphon site.

Transfers (`transfers.py`, one per step): store -> waiting transport first, then extractor -> transport, then
extractor -> store; a transport waiting at a site whose store is empty and with no extractor giving is released
(it goes with what it holds). The API wants both ships at the same waypoint in orbit (4271): every stand-by orbits.
Ships come from params or are borrowed from pools (Dispatcher lending): a site without `store`, and transports up to
`transports_wanted`, are asked for with `ship_request()`; lent ships go back when the actor ends.

Crash safety as in MultiStepSupplier: legs decide from their holds as last read or as written from a transfer
response; a lost or refused transfer makes both legs read their ships again; a reloaded actor looks at once. A
failed cycle backs its ship off (2, 4, ... 30 min); after MAX_FAILURES in a row the ship is given up, and once every
extractor is, the actor fails (ExtractionError). It runs until cancelled, or winds down after `max_trips` sale trips
or a `stop_extraction` change: no new cycles, every stand-by released, DONE once every leg has ended.

Far sites (beyond the tank from fuel): every leg's trip may carry FUEL in the hold (TravelTo `use_cargo_fuel`, bought
only where the trip needs it) and keeps the escape FUEL there; no leg moves, sells or jettisons FUEL (`keep`). With
the site's `drift`, its extractors, store and surveyor fly there with only the fuel to DRIFT out where no CRUISE
escape fits (the surveyor has no hold); parked there they need no fuel.

`rank.py`: `good_values` (each good's net value per unit hauled from a site), `rank_sites` (MINE by surveys, SIPHON
by gases; with `crafts`, per ship `access.py`: `site_access`, how it gets there and away); `candidates.py`:
`survey_candidates`. Jobs (`job.py`): `extraction`, `survey_sites`.
"""
from actors.extraction.access import Craft, SiteAccess, craft_of, fuel_stations, site_access
from actors.extraction.actor import Extraction
from actors.extraction.candidates import DEFAULT_MAX_DISTANCE, survey_candidates
from actors.extraction.job import extraction_job, survey_sites_job
from actors.extraction.rank import HAUL_TIME_VALUE, SIPHON_GOODS, Hauler, SiteRank, good_values, rank_sites
from actors.extraction.stand import SiteRole, SiteStand, SiteStandState
from actors.extraction.state import ExtractionError, ExtractionState, SiteSpec, stop_extraction

__all__ = [
    "Craft", "DEFAULT_MAX_DISTANCE", "Extraction", "ExtractionError", "ExtractionState", "HAUL_TIME_VALUE", "Hauler",
    "SIPHON_GOODS", "SiteAccess", "SiteRank", "SiteRole", "SiteSpec", "SiteStand", "SiteStandState", "craft_of",
    "extraction_job", "fuel_stations", "good_values", "rank_sites", "site_access", "stop_extraction",
    "survey_candidates", "survey_sites_job",
]
