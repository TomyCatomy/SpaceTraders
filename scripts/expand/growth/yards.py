"""The freighter's shipyard prices kept fresh, so an order goes where it is cheapest: a yard with a ship of ours is
read again every `yard_refresh`; one without gets a probe parked (a rule, for an idle probe of its system)."""
from scripts.common.actions import Action
from scripts.common.api import AddRule, Do, Match, Policy, Rule, Start, StartActor
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

RULE = "expand-yard-"
PARKED = 5  # most yards a probe is parked at


async def keep_yard_prices(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    g = progress.growth
    if g.yards_at is not None and (look.now - g.yards_at).total_seconds() < cfg.yard_refresh:
        return []
    g.yards_at = look.now
    yards = await _yards(hq, look, progress, cfg)
    ours = {s.waypoint for s in look.ships if s.nav_status != "IN_TRANSIT"}
    rules = {r.id for r in Policy.model_validate((await hq.observation()).policy).rules}
    actions = [_read(w) for w in yards if w in ours]
    empty = [w for w in yards if w not in ours and RULE + w not in rules]
    return actions + [_park(w) for w in empty[:max(0, PARKED - sum(r.startswith(RULE) for r in rules))]]


async def seller_known(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> bool:
    """A price was seen somewhere, or a known shipyard lists the freighter."""
    if await hq.ship_type_prices(cfg.freighter_type):
        return True
    listed = any(cfg.freighter_type in f.shipyards for f in progress.systems.values())
    return listed or bool(await _yards(hq, look, progress, cfg))


async def _yards(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[str]:
    """The known shipyards that sell the freighter, home's first."""
    reached = [s for s, f in progress.systems.items() if f.reached and cfg.freighter_type in f.shipyards]
    found = []
    for system in dict.fromkeys([look.system, *reached]):
        found += [y.symbol for y in await hq.shipyards(system)
                  if any(t.type == cfg.freighter_type for t in y.shipyard.shipTypes)]
    return found


def _read(waypoint: str) -> Action:
    state = {"kind": "fetch_shipyard", "system": waypoint.rsplit("-", 1)[0], "waypoint": waypoint, "max_age": None}
    return Action(f"yard:{waypoint}", f"read the freighter price at {waypoint}", StartActor(state=state), quiet=True)


def _park(waypoint: str) -> Action:
    rule = Rule(id=RULE + waypoint, match=Match(frames=["FRAME_PROBE"]), do=Do(start=Start(
        kind="station", params={"waypoint": waypoint, "stay": True, "unique": True})))
    return Action(f"yard:park:{waypoint}", f"keep a probe at {waypoint}, which sells freighters",
                  AddRule(rule=rule.model_dump(mode="json"), position=0))
