"""What can be surveyed, and which waypoint a surveyor should survey."""
import math
from datetime import timedelta

from models.fleet.ship import Mount
from models.systems.waypoint import Waypoint

SURVEYABLE_TYPES = ("ENGINEERED_ASTEROID", "ASTEROID_FIELD", "ASTEROID", "ASTEROID_BASE")  # preference on ties


# Which goods a deposit trait suggests. Approximate: the API does not say which goods a trait stands for.
TRAIT_GOODS: dict[str, frozenset[str]] = {
    "COMMON_METAL_DEPOSITS": frozenset({"IRON_ORE", "COPPER_ORE", "ALUMINUM_ORE"}),
    "PRECIOUS_METAL_DEPOSITS": frozenset({"SILVER_ORE", "GOLD_ORE", "PLATINUM_ORE"}),
    "RARE_METAL_DEPOSITS": frozenset({"URANITE_ORE", "MERITIUM_ORE"}),
    "MINERAL_DEPOSITS": frozenset({"QUARTZ_SAND", "SILICON_CRYSTALS", "PRECIOUS_STONES", "DIAMONDS"}),
    "ICE_CRYSTALS": frozenset({"ICE_WATER", "AMMONIA_ICE", "LIQUID_HYDROGEN", "LIQUID_NITROGEN"}),
}


DEFAULT_MIN_VALIDITY = timedelta(minutes=10)


DEFAULT_TARGET = 10  # the survey job's default `target`


class SurveyError(Exception):
    """A survey order that cannot work (no surveyor, no surveyable waypoint, another system). Permanent."""


def can_survey(mounts: list[Mount] | list[str]) -> bool:
    """Whether a ship with these mounts (models or symbols) has a surveyor."""
    return any((m if isinstance(m, str) else m.symbol).startswith("MOUNT_SURVEYOR") for m in mounts)


def _traits(w: Waypoint) -> set[str]:
    return {t.symbol for t in w.traits or []} | {m.symbol for m in w.modifiers or []}


def pick_waypoint(waypoints: list[Waypoint], goods: list[str], position: str | None) -> str | None:
    """
    The waypoint to survey for `goods`: a surveyable type; most wanted goods suggested by its traits first (with no
    goods every candidate ties), not STRIPPED before stripped, then the nearest to `position`, then by type
    (`SURVEYABLE_TYPES` order) and symbol. None if the list has no surveyable waypoint. Pure.
    """
    here = next(((w.x, w.y) for w in waypoints if w.symbol == position), (0, 0))
    candidates = [w for w in waypoints if w.type in SURVEYABLE_TYPES]
    return min(candidates, key=lambda w: _rank(w, set(goods), here)).symbol if candidates else None


def _rank(w: Waypoint, wanted: set[str], here: tuple[int, int]) -> tuple:
    traits = _traits(w)
    suggested = set().union(*(TRAIT_GOODS.get(t, frozenset()) for t in traits))
    return (-len(wanted & suggested), "STRIPPED" in traits, math.hypot(w.x - here[0], w.y - here[1]),
            SURVEYABLE_TYPES.index(w.type), w.symbol)
