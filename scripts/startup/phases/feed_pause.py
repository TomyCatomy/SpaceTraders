"""The loss pause: while a maker's supply of an input is HIGH or more, no feed of it runs at a loss."""
import math

from scripts.startup.actions import Action, wait
from scripts.startup.api import UpdateOperation
from scripts.startup.config import StartupConfig
from scripts.startup.feeders import FEED_LABEL
from scripts.startup.observe import Observation
from scripts.startup.plan import EXTRACT, SUPPLY_ORDER
from scripts.startup.plan.worth import FUEL_PRICE, load_profit
from scripts.startup.progress import Progress

HOLD = 40  # a light shuttle's, when the feeding ship is not known


def supply_of(obs: Observation, market: str, good: str) -> str | None:
    """The maker's own supply of the input: its import row's last known reading."""
    quote = obs.quotes.get((market, good))
    if quote is not None and quote.supply is not None:
        return quote.supply
    return obs.traders.get(good, {}).get(market, (False, None))[1]


def glutted(obs: Observation, market: str, good: str) -> bool:
    supply = supply_of(obs, market, good)
    return supply in SUPPLY_ORDER and SUPPLY_ORDER.index(supply) >= SUPPLY_ORDER.index("HIGH")


def profit(obs: Observation, market: str, good: str, source: str, units: int, ship: str | None) -> float | None:
    """What one load of this feed makes; None while a price it needs is unknown."""
    quote = obs.quotes.get((market, good))
    if quote is None or quote.sell_price is None:
        return None
    info = obs.ships.get(ship) if ship else None
    load = min(units, (info and info.cargo_capacity) or HOLD)
    if source == EXTRACT:
        return load_profit(quote.sell_price, 0, load, 0)
    sellers = [q for (m, g), q in obs.quotes.items() if g == good and m != market and q.listing != "IMPORT"]
    if not sellers:
        return None
    seller = min(sellers, key=lambda q: (q.purchase_price, q.market))
    coords = obs.coords()
    far = math.dist(coords[seller.market], coords[market]) if {seller.market, market} <= coords.keys() else 0.0
    fuel = min((q.purchase_price for (_, g), q in obs.quotes.items() if g == "FUEL"), default=FUEL_PRICE)
    return load_profit(quote.sell_price, seller.purchase_price, load, far, fuel)


def paused(obs: Observation, market: str, good: str, source: str, units: int, ship: str | None) -> Action | None:
    """Why no feed starts into a HIGH maker: it would lose money, or that cannot be told. None: go ahead."""
    if not glutted(obs, market, good):
        return None
    made = profit(obs, market, good, source, units, ship)
    if made is not None and made >= 0:
        return None
    why = "its profit is unknown" if made is None else f"a load would lose {-made:.0f} credits"
    return wait(f"pause:feed:{market}:{good}", f"feed {good} to {market} paused: the maker's supply of it is "
                                               f"{supply_of(obs, market, good)} and {why}")


def priced_out(obs: Observation, market: str, good: str, source: str, units: int, ship: str | None,
               cap: int) -> Action | None:
    """Why a buying feed would end at once: a unit loses more than `cap`, so its buyers would buy none."""
    made = None if source == EXTRACT else profit(obs, market, good, source, units, ship)
    info = obs.ships.get(ship) if ship else None
    load = min(units, (info and info.cargo_capacity) or HOLD)
    if made is None or -made / load <= cap:
        return None
    return wait(f"priced:feed:{market}:{good}", f"feed {good} to {market} not started: a unit would lose "
                                                f"{-made / load:.0f} credits, over the {cap} the feed may lose")


def stop_losses(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """Running feeds that would keep buying at a loss into a HIGH maker: their loss limit goes to 0, so they buy no
    more at a loss, sell what they carry and end by themselves."""
    actions = []
    for run in obs.of_kind("supply_plan"):
        labels = obs.operations.get(run.actor_id, {}).get("labels") or []
        if run.source == EXTRACT or run.max_loss_per_unit == 0 or not any(x.startswith(FEED_LABEL) for x in labels):
            continue
        if not glutted(obs, run.market, run.good):
            continue
        made = profit(obs, run.market, run.good, run.source or "buy", HOLD, run.ship)
        key = f"pause:stop:{run.actor_id}"
        since = progress.since(key, obs.now)
        if made is None or made >= 0 or (since is not None and since < cfg.feed_retry):
            continue
        text = (f"stop buying {run.good} at a loss for {run.market}: the maker's supply of it is "
                f"{supply_of(obs, run.market, run.good)} and a load would lose {-made:.0f} credits "
                f"(max_loss_per_unit 0 on {run.actor_id})")
        actions.append(Action(key, text, UpdateOperation(operation_id=run.actor_id, params={"max_loss_per_unit": 0})))
    return actions
