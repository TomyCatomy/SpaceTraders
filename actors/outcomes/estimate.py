"""What each operation kind expects to make, read off the estimates its state already keeps (pure)."""
from dataclasses import dataclass, field
from typing import Any

from actors.extraction import extraction_view
from runtime.state import BaseState


@dataclass(frozen=True)
class Estimate:
    expected: int | None = None  # credits over the whole opportunity (None: only a rate, or nothing, is known)
    per_hour: float | None = None
    source: str | None = None  # planner, prospect, measured, model, loss_cap
    inputs: dict[str, Any] = field(default_factory=dict)


def estimate(state: BaseState) -> Estimate | None:
    """The estimate of a top-level operation's state, or None for kinds that log nothing (scout, survey, trade: its
    rounds log themselves)."""
    return _BY_KIND.get(state.kind, lambda s: None)(state)


def _contract(s) -> Estimate:
    """The profit check (actors/contract_plan/margin.py): payment less goods and rough fuel at the known prices."""
    return Estimate(s.expected_margin, None, "planner",
                    {"contract": s.contract_id, "on_accepted": s.on_accepted, "on_fulfilled": s.on_fulfilled,
                     "accepted_at_loss": s.accepted_at_loss})


def _supply(s) -> Estimate:
    """A supply run is bounded, not forecast: the worst case is its total loss cap (else units x per-unit cap)."""
    cap = s.max_total_loss if s.max_total_loss is not None else s.max_loss_per_unit * s.units
    return Estimate(-cap, None, "loss_cap", {"market": s.market, "good": s.good, "units": s.units,
                                             "max_loss_per_unit": s.max_loss_per_unit, "source": s.source,
                                             "max_total_loss": s.max_total_loss})


def _gate(s) -> Estimate:
    """A gate is bought, not earned: what the batches were budgeted (spent plus still committed) as a loss."""
    return Estimate(-(s.spent + s.inflight.get("spent", 0) + s.committed), None, "planner",
                    {"gate": s.gate, "remaining": dict(s.remaining), "committed": s.committed, "spent": s.spent})


def _extraction(s) -> Estimate:
    """The sites' credits per hour (their sale's prices x the extractors' measured or default rates)."""
    sites = [{k: v for k, v in site.items() if k in ("waypoint", "mode", "units_per_hour", "credits_per_hour")}
             | {"measured": all(not e["default_rate"] for e in site["extractors"]) and bool(site["extractors"])}
             for site in extraction_view(s)["sites"]]
    known = [site["credits_per_hour"] for site in sites if site["credits_per_hour"] is not None]
    source = "measured" if sites and all(site["measured"] for site in sites) else "model"
    return Estimate(None, round(sum(known), 1) if known else None, source if known else None, {"sites": sites})


_BY_KIND = {"contract_plan": _contract, "supply_plan": _supply, "build_gate": _gate, "extraction": _extraction}
