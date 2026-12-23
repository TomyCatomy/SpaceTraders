"""Put the two systems, their markets and shipyards, the fleet and the contracts into a DemoServer."""
from harness.fake_server.fakes import FakeGood
from runtime.clock import Clock
from scripts.ui_demo.world.contracts import add_contracts
from scripts.ui_demo.world.fleet import add_fleet
from scripts.ui_demo.world.geography import DEPOSITS, GASES, GATE, HOME, OTHER, OTHER_WAYPOINTS, PLANETS, belt
from scripts.ui_demo.world.goods import BASE, FACTORS, HOME_MARKETS, OTHER_MARKETS, VOLUMES
from scripts.ui_demo.world.server import AGENT, DemoServer
from scripts.ui_demo.world.shipyards import add_shipyards

MATERIALS = {"FAB_MATS": (4000, 1720), "ADVANCED_CIRCUITRY": (1200, 410)}
CREDITS = 2_480_000


def build_world(clock: Clock) -> DemoServer:
    server = DemoServer(clock=clock, credits=CREDITS, system=HOME, agent_symbol=AGENT)
    server.base_prices = {}
    for system, waypoints in ((HOME, [*PLANETS, *belt()]), (OTHER, OTHER_WAYPOINTS)):
        for spec in waypoints:
            _add_waypoint(server, system, *spec)
    for system, markets in ((HOME, HOME_MARKETS), (OTHER, OTHER_MARKETS)):
        for name, lists in markets.items():
            _add_goods(server, f"{system}-{name}", lists)
    _part_neighbours(server)
    server.waypoints[GATE].connections = [f"{OTHER}-I9"]
    server.waypoints[GATE].materials = dict(MATERIALS)
    server.waypoints[f"{OTHER}-I9"].connections = [GATE]
    add_shipyards(server)
    add_fleet(server)
    add_contracts(server)
    return server


def _add_waypoint(server: DemoServer, system: str, name: str, type: str, x: int, y: int, market: bool,
                  traits: list[str]) -> None:
    wp = server.add_waypoint(f"{system}-{name}", x, y, sells_fuel=market, marketplace=market)
    wp.type, wp.traits = type, list(traits)
    if type == "GAS_GIANT":
        wp.deposits = list(GASES)
    elif "ASTEROID" in type and type != "ASTEROID_BASE":
        wp.deposits = list(DEPOSITS)


def _part_neighbours(server: DemoServer) -> None:
    """Markets sharing coordinates do not buy each other's goods: a route of no distance would pay without end."""
    for wp in server.waypoints.values():
        near = [w for w in server.waypoints.values() if w is not wp and (w.x, w.y) == (wp.x, wp.y)]
        sold = {g for w in near for g, good in w.goods.items() if good.type != "IMPORT"}
        for good in [g for g, info in wp.goods.items() if info.type == "IMPORT" and g in sold]:
            del wp.goods[good]
            del server.base_prices[wp.symbol, good]


def _add_goods(server: DemoServer, waypoint: str, lists: tuple[str, str, str]) -> None:
    for type, names in zip(("EXPORT", "IMPORT", "EXCHANGE"), lists):
        buy, sell = FACTORS[type]
        for good in names.split():
            price, sells = round(BASE[good] * buy), round(BASE[good] * sell)
            server.waypoints[waypoint].goods[good] = FakeGood(type, price, VOLUMES[type], sell=sells)
            server.base_prices[waypoint, good] = (price, sells)
