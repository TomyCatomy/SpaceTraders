"""
Inter-system trading with the big-hold ships (the freighters), planned across every known market; a pure client of
HQ's HTTP API (design and backtest: docs/design/haul.md). `python -m scripts.haul` runs it on its own, and
`scripts.expand` runs it beside itself (`service.py` keeps the two from hauling at once).

Each tick an idle freighter gets one leg: with goods aboard a sale (the market paying best per hour, jumps included),
else a purchase at the market whose (buy, sell) pair earns most per hour, filled with several goods. Both legs are
plain `sequence` actors (travel through the gates, then `acquire_buy` with a price ceiling, or `sell_cargo`), so HQ
finishes them without the script, and a restarted script carries on from what the ships hold. The ships are held, so
no other automation takes them.

Submodules: `config`, `model`, `impact`, `claims`, `universe`, `pairs`, `deal`, `plan` (pure); `hq`, `look`, `orders`,
`fleet`, `controller`, `dispatch`, `settle`, `record`, `service`.
"""
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.controller import HaulController
from scripts.common.haul.fleet import haulable
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.service import HaulService

__all__ = ["HaulConfig", "HaulController", "HaulHq", "HaulService", "haulable"]
