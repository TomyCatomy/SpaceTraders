"""Sums over the completed trades of a list."""
from runtime.trades.model import COMPLETED, Trade, TradeTotals


def totals(trades: list[Trade]) -> TradeTotals:
    done = [t for t in trades if t.stage == COMPLETED]
    sums = {name: sum(getattr(t, name) for t in done)
            for name in ("units", "buy_cost", "sale_revenue", "fuel_cost", "jump_cost")}
    net = sums["sale_revenue"] - sums["buy_cost"]
    return TradeTotals(trades=len(done), net=net, net_after_travel=net - sums["fuel_cost"] - sums["jump_cost"],
                       winners=sum(t.net > 0 for t in done), losers=sum(t.net < 0 for t in done), **sums)
