"""A running top-level actor as `GET /observation` shows it. One type for all kinds: a field its kind lacks keeps its
default."""
from datetime import datetime

from pydantic import BaseModel


class Site(BaseModel):
    """A site of a running extraction."""
    waypoint: str
    mode: str = "MINE"
    extractors: list[str] = []
    surveyor: str | None = None
    prefer_goods: list[str] = []
    goods: dict[str, str] = {}
    backup: dict[str, str] = {}
    drift: bool = False
    sell_at: list[str] = []  # the markets next to it its extractors sell at


def given(modes: dict[str, str | None] | None) -> dict[str, str]:
    """The modes in a site setting that set something, as HQ stores them (these words, or None, clear a mode)."""
    return {g.upper(): m.lower() for g, m in (modes or {}).items()
            if m is not None and m.lower() not in ("default", "none", "")}


class Batch(BaseModel):
    ship: str
    good: str


class Template(BaseModel):
    """What each ship of a multi-ship operation runs."""
    kind: str
    system: str | None = None


class RunningActor(BaseModel):
    kind: str
    actor_id: str
    paused: bool = False
    finished: bool = False
    last_error: str | None = None
    parked: str | None = None  # why the actor itself does nothing by design
    parked_note: str | None = None  # ... or any actor under it
    ship: str | None = None  # scout_probe, sequence, stay, supply_plan
    at: str | None = None  # stay
    since: datetime | None = None  # stay: once it has arrived
    dest: str | None = None  # station
    then: dict | list[dict] | None = None  # station, buy_ships: what the ship is for on arrival
    balanced: bool = False  # scout_probe
    ships: list[str] = []  # multi_ship
    lent: list[str] = []
    idle: list[str] = []  # ... whose copy has ended or waits for work
    template: Template | None = None
    market: str | None = None  # supply_plan
    good: str | None = None
    source: str | None = None
    reason: str | None = None
    sold: int = 0
    max_loss_per_unit: int | None = None
    wind_down: bool = False
    expected_margin: int | None = None  # contract_plan
    buyers: list[str] = []  # ... its own buyers
    borrowed: list[str] = []  # build_gate
    batches: dict[str, Batch] = {}
    waiting: dict[str, str] = {}
    spent: int = 0
    max_spend: int | None = None
    borrow: int = 0
    base_prices: dict[str, int] = {}
    max_unit_price: dict[str, int] | int | None = None
    sites: list[Site] = []  # extraction
    all_ships: list[str] = []
    transports: list[str] = []
    sizing: dict = {}  # transports needed (actors/extraction/sizing.py)
    cycles: dict[str, int] = {}
    yields: dict[str, list[list[float]]] = {}
    ship_failures: dict[str, int] = {}
    problems: list[str] = []
    legs: list[str] = []  # the ships a leg runs for
    site_yields: dict[str, list[str]] = {}  # site -> what it is known to give
    stopping: bool = False

    def limit(self, good: str) -> int | None:
        """A BuildGate's price ceiling for `good`."""
        return self.max_unit_price.get(good) if isinstance(self.max_unit_price, dict) else self.max_unit_price
