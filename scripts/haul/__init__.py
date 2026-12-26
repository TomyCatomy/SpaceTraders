"""
The haul script: inter-system trading with the big-hold ships (the freighters), planned across every known market.

    python -m scripts.haul --hq http://127.0.0.1:8000 --report haul.json [--config haul-config.json]
    python -m scripts.haul --hq ... --report haul.json --release      # give the ships back to automation

A pure client of HQ's HTTP API (design and backtest: docs/design/haul.md). Each tick an idle freighter gets one leg:
with goods aboard a sale (the market paying best per hour, jumps included), else a purchase at the market whose
(buy, sell) pair earns most per hour, filled with several goods. Both legs are plain `sequence` actors (travel through
the gates, then `acquire_buy` with a price ceiling, or `sell_cargo`), so HQ finishes them without the script, and a
restarted script carries on from what the ships hold. The ships are held, so no other automation takes them.

Submodules: `config`, `model`, `impact`, `claims`, `universe`, `pairs`, `deal`, `plan` (pure); `hq`, `look`, `orders`,
`fleet`,
`controller`, `dispatch`, `settle`, `record`.
"""
