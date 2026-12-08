"""Cache keys: list snapshot keys, and the parts of a market or shipyard read kept separately."""
from dataclasses import dataclass
from datetime import datetime
from typing import TypeVar

from pydantic import TypeAdapter

from models.systems.market import TradeGood
from models.systems.shipyard import ShipyardShip

T = TypeVar("T")


def list_key(base: str, **filters: str | None) -> str:
    """The snapshot key of a list query: `base` plus its filters that are set, e.g. "waypoints:X1?traits=MARKET"."""
    parts = "&".join(f"{name}={value}" for name, value in sorted(filters.items()) if value is not None)
    return f"{base}?{parts}" if parts else base


def waypoints_list_key(system: str, traits: str | None = None) -> str:
    return list_key(f"waypoints:{system}", traits=traits)


SHIPS_LIST_KEY = "ships"


@dataclass(frozen=True)
class ListSnapshot:
    key: str
    total: int
    members: list[str]
    fetched_at: datetime


_TRADE_GOODS = TypeAdapter(list[TradeGood])


_SHIPYARD_SHIPS = TypeAdapter(list[ShipyardShip])


_LISTINGS = (("exports", "EXPORT"), ("imports", "IMPORT"), ("exchange", "EXCHANGE"))
