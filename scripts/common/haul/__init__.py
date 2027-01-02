"""
Inter-system trading with the big-hold ships (the freighters), planned across every known market; a pure client of
HQ's HTTP API (design and backtest: docs/design/haul.md). `python -m scripts.haul` runs it on its own, and
`scripts.expand` runs it beside itself (`service.py` keeps the two from hauling at once).

Each tick an idle freighter gets one leg: with goods aboard a sale (the market paying best per hour, jumps included),
else a purchase at the market whose (buy, sell) pair earns most per hour, filled with several goods. Both legs are
plain `sequence` actors, so HQ finishes each without the script and a restarted script carries on from what the ships
hold: a purchase is the way through the gates and `acquire_buy` with a price ceiling; a sale is the way and a market
read, then one `sell_cargo` transaction an order while the price is at or above a floor (`floor.py`,
`sale.py`), never more than `max_loss` under cost (`cost.py`). The ships are held, so
no other automation takes them.

Submodules: `config`, `model`, `impact`, `claims`, `universe`, `pairs`, `deal`, `plan`,
`route` (further stops in the same systems),
`chain` (a leg judged by the trades it starts),
`floor`, `penalty` (the expected shortfall of a leg), `refit` (it, from finished trips) (pure);
`wanted` (timed reads of the likely next markets),
`hq`, `budget` (the freighters' own HQ budget), `claimed`, `look`,
`check` and `readable` (old prices of a big leg read first), `orders`, `cost`, `fleet`, `controller`,
`dispatch`, `sale`, `settle`, `carry` (goods a trip could not sell), `record`, `service`;
`trip` (each haul's plan and actuals), `gap` (their difference by cause, `python -m scripts.haul.gap`).
"""
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.controller import HaulController
from scripts.common.haul.fleet import haulable
from scripts.common.haul.gap import gap_report
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.look import Look
from scripts.common.haul.record import load as load_record
from scripts.common.haul.record import unsold
from scripts.common.haul.service import HaulService

__all__ = ["HaulConfig", "HaulController", "HaulHq", "HaulService", "Look", "gap_report", "haulable",
           "load_record", "unsold"]
