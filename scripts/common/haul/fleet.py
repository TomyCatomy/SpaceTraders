"""Which ships are hauled with, and getting them (and giving them back) without fighting another controller."""
from scripts.common.api import RemoveMembers
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import HaulHq, Vessel


def haulable(symbol: str, role: str, capacity: int, cfg: HaulConfig) -> bool:
    """Whether hauling takes this ship: a big hold, not the command ship, not excluded."""
    return capacity >= cfg.min_cargo and role != "COMMAND" and symbol not in cfg.exclude


def haulers(ships: list[Vessel], cfg: HaulConfig) -> list[Vessel]:
    found = [s for s in ships if haulable(s.symbol, s.registration_role, s.cargo.capacity, cfg)]
    return sorted(found, key=lambda s: s.symbol)[:cfg.max_ships]


async def take(hq: HaulHq, ship: Vessel, taken: set[str]) -> str | None:
    """None once the ship is ours (held, nothing running); else what is waited for. A held ship is left alone by
    every rule and by `scripts.expand`; a trade pool's member leaves it after its round and is then held. A ship
    someone else holds is theirs."""
    if ship.state == "held":
        return None if ship.symbol in taken else "held by someone else (POST /fleet/ships/release to haul with it)"
    if ship.state == "idle":
        if not await hq.hold([ship.symbol]):
            return "HQ would not hold it"
        taken.add(ship.symbol)
        return None
    if ship.state == "working" and ship.operation_kind == "trade" and ship.operation_id:
        order = RemoveMembers(operation_id=ship.operation_id, ships=[ship.symbol], finish_task=True)
        result = await hq.execute(order)
        if not result.ok:
            return f"in a trade pool: {result.error}"
        taken.add(ship.symbol)
        return "leaving its trade pool after its round"
    return f"busy with {ship.operation_kind or ship.state}"


async def give_back(hq: HaulHq, ships: list[Vessel], taken: set[str], running: set[str]) -> list[str]:
    """Release the ships this script held that run no leg of its own now."""
    held = [s.symbol for s in ships if s.state == "held" and s.symbol in taken and s.symbol not in running]
    if not held or not await hq.release(held):
        return []
    taken.difference_update(held)
    return held
