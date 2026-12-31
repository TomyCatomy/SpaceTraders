"""A probe kept at every shipyard known to sell the freighter (no cap), so its price is read and an order buys at once.
A yard with no ship staying there, on its way or ordered gets one: the nearest probe (a free one, else one taken out of
the exploration, sent once it has let go), else a bought one. `growth.yard_probes` holds each yard's choice until HQ
shows its actor, so no two yards take one probe and nothing is asked twice."""
from scripts.common.actions import Action, wait
from scripts.common.api import BuyShips, DeleteRule, Policy, RemoveMembers, ShipInfo, StartOperation
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.probes_near import covered, nearest
from scripts.expand.growth.yards import seller_yards
from scripts.expand.growth_record import YardProbe
from scripts.expand.hq import ExpandHq
from scripts.expand.look import PROBE, Look
from scripts.expand.markets.paths import system_of
from scripts.expand.progress import ExpandProgress

OLD_RULE = "expand-yard-"  # an earlier version's rules, which only an idle probe of the system ever matched
GIVE_UP = 3600.0  # a taken probe that has not let go by now: choose again
ANY_JUMPS = 1_000


async def station_probes(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    view = await hq.observation()
    yards = await seller_yards(hq, look, progress, cfg)
    there = covered(view.actors)
    g = progress.growth
    g.yard_probes = {w: p for w, p in g.yard_probes.items() if w in yards and w not in there
                     and (look.now - p.at).total_seconds() < (GIVE_UP if p.ship else cfg.retry_seconds)}
    taken = {*there.values(), *(p.ship for p in g.yard_probes.values())}
    # one order of ours at a time (explore's `local` orders run beside it)
    ordering = None in there.values() or any(p.ship is None for p in g.yard_probes.values())
    actions = _drop_old_rules(view.policy)
    for waypoint in (w for w in yards if w not in there):
        chosen = g.yard_probes.get(waypoint)
        if chosen is not None:
            actions += _follow(look, progress, cfg, waypoint, chosen)
        elif ship := await nearest(hq, look, progress, waypoint, taken):
            taken.add(ship.symbol)
            actions.append(_choose(look, progress, waypoint, ship))
        elif not ordering:
            ordering = True
            g.yard_probes[waypoint] = YardProbe(at=look.now)
            actions.append(_order(waypoint, cfg))
    return actions


def _drop_old_rules(policy: dict) -> list[Action]:
    old = [r.id for r in Policy.model_validate(policy).rules if r.id.startswith(OLD_RULE)]
    return [Action(f"rule:{r}", f"probes are stationed directly now: delete rule {r}", DeleteRule(rule_id=r))
            for r in old]


def _choose(look: Look, progress: ExpandProgress, waypoint: str, ship: ShipInfo) -> Action:
    progress.growth.yard_probes[waypoint] = YardProbe(at=look.now, ship=ship.symbol)
    return _take(look, waypoint, ship) if _explores(look, ship.symbol) else _send(waypoint, ship)


def _follow(look: Look, progress: ExpandProgress, cfg: ExpandConfig, waypoint: str, chosen: YardProbe) -> list[Action]:
    """A chosen probe is sent once nothing holds it; an order only waits."""
    ship = next((s for s in look.ships if s.symbol == chosen.ship), None)
    if ship is None or ship.symbol in look.leased or _explores(look, ship.symbol):
        return [wait(f"probe:{waypoint}", f"waiting for a probe for {waypoint}")]
    since = progress.since(f"probe:send:{waypoint}", look.now)
    return [] if since is not None and since < cfg.retry_seconds else [_send(waypoint, ship)]


def _explores(look: Look, ship: str) -> bool:
    return look.running is not None and any(m.ship == ship for m in look.running.ships)


def _take(look: Look, waypoint: str, ship: ShipInfo) -> Action:
    command = RemoveMembers(operation_id=look.running.id, ships=[ship.symbol])
    return Action(f"probe:take:{waypoint}", f"take {ship.symbol} from the exploration for {waypoint}, which sells "
                                            "freighters", command)


def _stay(waypoint: str) -> dict:
    return {"waypoint": waypoint, "stay": True, "unique": True}


def _send(waypoint: str, ship: ShipInfo) -> Action:
    params = _stay(waypoint)
    if ship.system != system_of(waypoint):
        params = {"waypoint": waypoint, "jump": True, "then": {"job": "station", "params": params}}
    command = StartOperation(kind="station", ships={"ship": [ship.symbol]}, params=params)
    return Action(f"probe:send:{waypoint}", f"keep {ship.symbol} at {waypoint}, which sells freighters", command)


def _order(waypoint: str, cfg: ExpandConfig) -> Action:
    then = [{"job": "station", "params": {**_stay(waypoint), "jump": True}}]
    command = BuyShips(ship_type=PROBE, delivery=True, deliver_to=waypoint, then=then,
                       max_price=cfg.max_probe_price, max_jumps=ANY_JUMPS)
    return Action(f"probe:buy:{waypoint}", f"no probe to be had: buy one for {waypoint}, which sells freighters",
                  command)
