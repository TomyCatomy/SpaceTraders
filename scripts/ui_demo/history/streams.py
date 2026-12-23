"""The kinds of money movements, each as a generator over the hours its operation ran."""
from datetime import timedelta

from scripts.ui_demo.history.entries import Book
from scripts.ui_demo.world.goods import BASE

ROUTES = [("FAB_MATS", "B7", "J60"), ("ELECTRONICS", "E46", "A4"), ("EQUIPMENT", "C40", "G52"),
          ("MACHINERY", "B7", "C39"), ("CLOTHING", "A1", "E46"), ("MEDICINE", "A1", "C40")]
# history operation (None: the running one), contract id, hours ago, good, units bought
CONTRACTS = [("h-contract-1", "cmf2b8xq10007", 41, "FOOD", 120), ("h-contract-2", "cmf4n1dr50003", 29, "IRON", 90),
             ("h-contract-3", "cmf5t9wz80012", 15, "COPPER", 200), (None, "cmf7kq2h90001", 1.3, "QUARTZ_SAND", 1720)]


def _times(book: Book, hours: float, until: float, every: float, spread: float):
    at = book.ago(hours)
    while at < book.ago(until):
        yield at
        at += timedelta(minutes=every * book.rng.uniform(1 - spread, 1 + spread))


def trade(book: Book, operation: str, actor_kind: str, ships: list[str], hours: float, until: float = 0) -> None:
    for n, ship in enumerate(ships):
        for at in _times(book, hours - n * 0.2, until, 26, 0.4):
            good, source, market = book.rng.choice(ROUTES)
            units = book.rng.choice([20, 40, 40])
            buy = round(BASE[good] * 0.72 * book.rng.uniform(0.92, 1.1)) * units
            book.add(at, "PURCHASE", -buy, ship, operation, actor_kind, good, units, source)
            gain = round(buy * book.rng.uniform(1.25, 1.75))
            book.add(at + timedelta(minutes=9), "SELL", gain, ship, operation, actor_kind, good, units, market)
            book.add(at + timedelta(minutes=10), "PURCHASE", -288, ship, operation, actor_kind, "FUEL", 4, market)


def extraction(book: Book, operation: str, ships: list[str], hours: float, until: float = 0) -> None:
    for ship in ships:
        for at in _times(book, hours, until, 17, 0.5):
            good = book.rng.choice(["IRON_ORE", "COPPER_ORE", "ALUMINUM_ORE", "LIQUID_HYDROGEN", "HYDROCARBON"])
            units = book.rng.randint(12, 40)
            price = round(BASE[good] * 1.34 * book.rng.uniform(0.85, 1.1))
            book.add(at, "SELL", price * units, ship, operation, "extraction", good, units, "B8")


def gate(book: Book, operation: str, ships: list[str], hours: float) -> None:
    for ship in ships:
        for at in _times(book, hours, 0, 48, 0.3):
            good, source, units = book.rng.choice([("FAB_MATS", "B7", 60), ("ADVANCED_CIRCUITRY", "F50", 20)])
            cost = round(BASE[good] * 0.72 * book.rng.uniform(0.95, 1.25)) * units
            book.add(at, "PURCHASE", -cost, ship, operation, "build_gate", good, units, source)


def contracts(book: Book, operation: str) -> None:
    """Payments are written as runtime/ledger.py does: the contract id as `good`, no units, no waypoint."""
    for name, id, ago, good, units in CONTRACTS:
        at = book.ago(ago)
        owner = name or operation
        book.add(at, "CONTRACT", 41_000, "1", owner, "contract_plan", id, 0, None)
        cost = round(BASE[good] * 0.86) * units
        book.add(at + timedelta(minutes=25), "PURCHASE", -cost, "12", owner, "contract_plan", good, units, "B7")
        if name is not None:  # the open one is not paid out yet
            book.add(at + timedelta(hours=2), "CONTRACT", round(cost * 1.3) + 60_000, "1", owner, "contract_plan",
                     id, 0, None)


def purchases(book: Book) -> None:
    for ago, ship, kind, price, yard in [(46, "F", "SHIP_LIGHT_HAULER", 301_000, "A2"),
                                         (33, "C", "SHIP_SURVEYOR", 34_800, "C40"),
                                         (26, "9", "SHIP_MINING_DRONE", 42_100, "C40"),
                                         (19, "11", "SHIP_LIGHT_HAULER", 319_400, "A2"),
                                         (11, "14", "SHIP_LIGHT_SHUTTLE", 94_600, "A2"),
                                         (3.5, "19", "SHIP_PROBE", 25_200, "A2")]:
        book.add(book.ago(ago), "SHIP_PURCHASE", -price, ship, None, "buy_ships", kind, 1, yard)


def jumps(book: Book, operation: str) -> None:
    for ago, ship in [(31, "19"), (29, "1A"), (7, "19")]:
        book.add(book.ago(ago), "JUMP", -5_140, ship, operation, "scout", "ANTIMATTER", 1, "I55")
