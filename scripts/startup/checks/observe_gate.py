"""The gate's reads: the construction site, the running BuildGate, prices and purchases."""
from datetime import timedelta
from typing import Any

from scripts.startup.checks.facts import GateFact, MaterialFact
from scripts.startup.checks.finding import CheckThresholds
from scripts.startup.observe import Observation


def observe_gate(obs: Observation, reader: Any) -> GateFact | None:
    site = reader.construction(obs.gate) if obs.gate else None
    if site is None or site.value.isComplete or obs.credits is None:
        return None
    builds = obs.of_kind("build_gate")
    if not builds:
        why = "no BuildGate runs"
    elif builds[0].paused:
        why = "BuildGate is paused"
    else:
        why = builds[0].parked() or builds[0].last_error or "BuildGate runs; see its batches"
    fulfilled = {m.tradeSymbol: m.fulfilled for m in site.value.materials}
    return GateFact(obs.credits, fulfilled, why)


def _short_of_cash(credits: int | None, build: Any, price: int) -> str | None:
    """Cash holding the buyer back, whatever its note about the price says."""
    if credits is not None and credits - build.credit_reserve < price:
        return f"cash {credits} is not a unit's price ({price}) above the gate's reserve {build.credit_reserve}"
    return None


def observe_materials(obs: Observation, reader: Any, th: CheckThresholds) -> dict[str, MaterialFact]:
    """Per material of the running BuildGate with a known price at or under its ceiling."""
    build = next((b for b in obs.of_kind("build_gate") if not b.paused), None)
    if build is None or not obs.gate_needs:
        return {}
    since = obs.now - timedelta(seconds=th.material_idle_seconds)
    entries = reader.ledger(since=since, limit=None)  # newest first, so reversed: the latest wins
    bought = {e.good: e.at for e in reversed(entries) if e.kind == "PURCHASE"}
    out = {}
    for good, remaining in obs.gate_needs.items():
        ceiling = build.limit(good)
        price = next((p.purchase_price for p in reader.cheapest(good, system=obs.system)
                      if p.listing != "IMPORT" and p.purchase_price > 0), None)
        if remaining <= 0 or price is None or (ceiling is not None and price > ceiling):
            continue  # a ceiling of 0 (paused) is below every price
        why = _short_of_cash(obs.credits, build, price) or build.waiting.get(good)
        flying = [b.ship for b in build.batches.values() if b.good == good]
        if why is None and flying:
            why = f"batches of {flying} run but have bought nothing"
        out[good] = MaterialFact(remaining, price, ceiling, bought.get(good), why)
    return out
