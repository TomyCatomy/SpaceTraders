"""
Where the earnings are invested (docs/design/growth.md). Each tick `watch` measures the freighters and settles the
mode: buy freighters (`buy`, paced by `pace`, ranked by `rank`, their yards' prices kept fresh by `yards`), explore
instead, or stop all ship investment (`verdict`); `allowance` caps what exploring spends on probes, and `cut` ends
shuttles and contracts once the freighters out-earn the shuttles. `metrics`: the pure sums.
"""
from scripts.expand.growth.buy import buy_freighters, note_order, owned
from scripts.expand.growth.cut import cut_shuttles
from scripts.expand.growth.watch import watch
from scripts.expand.growth.yards import keep_yard_prices

__all__ = ["buy_freighters", "cut_shuttles", "keep_yard_prices", "note_order", "owned", "watch"]
