"""
Business opportunities across every known system, from the cache alone (read-only, no API call): what an operator
asks at a check-in ("anything worth doing?"), built on the planners the actors use, so a number here is the number
the actor would act on.

`Prospecting(reader, now, ship, max_age, cooldown, max_jumps, actors)` (views.py) holds what the views share: the
trade ship (`fleet.py`: our fleet's most common trader by hold, speed and tank, else ShipSpec's defaults), the
price age limit and the running actors' states. Its views:
- `trade(system, kind)` (trade.py): `plan_routes` (prospect/score.py, i.e. `plan_trades`) over every known system's
  cached quotes at once, moved by our ledger trades and the running trade actors' plans (trade/impact.py), with
  every built link of every known gate (`known_links`) plus paths of up to `max_jumps` jumps (`multi_jump_links`,
  ANTIMATTER and cooldowns summed): routes within a system (`intra`) and between systems (`inter`, net of the
  jumps), best per hour first, where per hour is over the full cycle (cycle.py: buy -> sell plus the return
  sell -> buy, a return jump's ANTIMATTER and cooldown too; `plan_trades` itself is unchanged). With `ship` (a
  cached ship of ours; reach.py) each route also has `reach_seconds` / `reach_cost` (its trip from its cached
  position to the buy market, jumps included, its own speed and tank, priced by cycle.py's `best_leg`) and
  `first_cycle_per_hour` = `credits_per_trip` over reach + cycle; `rank="first_cycle"` orders by it.
- `extraction(system, mode)` (extraction.py): every asteroid and gas giant, ranked by `rank_sites` and
  `with_earnings` (extraction/), with the markets within SELL_HERE_DISTANCE (`nearby_markets`; co-located at 0) and
  what they buy of the yield at which trade volume (`spots.py`), the per-drone credits per hour both hauled and
  sold on the spot (`sale_values`), the drone's rate (`drones.py`: measured by our running extraction at the site,
  else our drone's mounts and cooldown, else earnings.py's defaults) and the nearest seller of a mining or siphon
  drone with its payback time. On the spot a drone's rate is `sale_model.py`'s cycle (hold-full of whole extractions,
  the sale in lots of the market's tradeVolume with our own price impact, the stop and flight); transports' lots
  move prices too; `source` is `measured` (our extraction's rate, or `measured_credits`: the ledger's net per hour
  once it spans 30 min) or `model`. Asteroids without valid surveys have `value_known` false.
- `ships(system, ship_type, factor)` (ships.py): each ship type's price at every yard, the cheapest and the
  outliers (over `factor` x the median, or under the median / `factor`).
- `all(system, kind, limit)` (ranked.py): one list of every kind, rates first, then ship price spreads by saving.
Each estimate carries the age of the oldest price it rests on; `Assumptions.notes` names the models. HQ: `GET
/prospects`, `/prospects/trade`, `/prospects/extraction`, `/prospects/ships`.
"""
from actors.prospect.opportunities.drones import DRONE_TYPES, drone_offer, measured_credits, measured_rates
from actors.prospect.opportunities.extraction import extraction_prospects
from actors.prospect.opportunities.fleet import fleet_extractor, fleet_spec
from actors.prospect.opportunities.models import (
    Assumptions,
    DroneOffer,
    ExtractionList,
    ExtractionProspect,
    Opportunity,
    ProspectList,
    ShipList,
    ShipTypePrices,
    SpotGood,
    SpotMarket,
    TradeList,
    TradeProspect,
    YardPrice,
)
from actors.prospect.opportunities.reach import NoShipPosition, UnknownShip
from actors.prospect.opportunities.ships import OUTLIER_FACTOR, ship_prospects
from actors.prospect.opportunities.trade import DEFAULT_MAX_JUMPS, trade_links, trade_prospects
from actors.prospect.opportunities.views import Prospecting

__all__ = [
    "Assumptions", "DEFAULT_MAX_JUMPS", "DRONE_TYPES", "DroneOffer", "ExtractionList", "ExtractionProspect",
    "NoShipPosition", "OUTLIER_FACTOR", "Opportunity", "ProspectList", "Prospecting", "ShipList", "ShipTypePrices",
    "SpotGood", "SpotMarket", "TradeList", "TradeProspect", "UnknownShip", "YardPrice", "drone_offer",
    "extraction_prospects", "fleet_extractor", "fleet_spec", "measured_credits", "measured_rates",
    "ship_prospects", "trade_links", "trade_prospects",
]
