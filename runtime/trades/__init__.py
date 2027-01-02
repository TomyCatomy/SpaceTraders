"""
The trade log: one `Trade` per buy lot of a trade actor or a route stop, with its sales, derived from the ledger.

    book = trade_log(rows, held, live)     # ledger rows oldest first; cached holds; running actor states
    totals(book)                           # completed trades only

Nothing is stored besides the ledger, so trades made before the log existed appear too. A lot is consecutive
purchases of a good by a ship at one market; sales are matched to the ship's newest open lot of the good (lots.py).
Which purchases are trades (lots.py, `is_trade`): the ledger's `source` is `trade` or `route_stop`; in rows written
before `source`, those of trade pools and trade jobs only (route trades of other operations cannot be told from
their supply buys), FUEL from OLD_FUEL_UNITS up (less is a refuel). Goods that left a hold without a sale
(delivered, jettisoned, transferred, or a sale whose response was lost) make the lot `abandoned` (held.py).
`planned`, `buying` and `selling` come from the running actors (live.py). Refuels and jumps made while trades were
open are split among them (costs.py), apart from `net`.
"""
from runtime.trades.book import trade_log
from runtime.trades.model import STAGES, Trade, TradeTotals
from runtime.trades.totals import totals

__all__ = ["STAGES", "Trade", "TradeTotals", "totals", "trade_log"]
