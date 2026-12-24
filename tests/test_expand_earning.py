"""The exploration is paid for while the agent keeps earning: a trade pool runs beside it, and the measured rate and
reserve decide how far it goes."""
import httpx
from support.expand import hooks, options, world
from support.explore import A, B, C, H, market
from support.hq import on_loop

from runtime.store import StateStore
from scripts.expand import ExpandPhase, run_expand

TRADER = "TESTER-9"


async def test_it_explores_on_measured_earnings_while_a_pool_trades(tmp_path):
    server, store = world(), StateStore.in_memory()
    for symbol, x in [(f"{H}-BUY", 10), (f"{H}-SELL", 20)]:
        server.add_waypoint(symbol, x, 0)
    server.add_good(f"{H}-BUY", "COPPER", "EXPORT", price=100, volume=20)
    server.add_good(f"{H}-SELL", "COPPER", "IMPORT", price=2_100, volume=20, sell=2_000)
    server.add_ship(TRADER, market(H), role="TRANSPORT")  # a hauler, not the command ship

    async def serving(url: str) -> None:
        with on_loop():
            async with httpx.AsyncClient(base_url=url, timeout=60) as http:
                trade = {"kind": "trade", "ships": {"ship": [TRADER]},
                         "params": {"price_max_age": 10_000_000}}
                for symbol in (f"{H}-BUY", f"{H}-SELL"):  # read the prices where the parked probes are
                    await http.post("/actors", json={"kind": "fetch_market", "system": H, "waypoint": symbol})
                for _ in range(1000):
                    started = await http.post("/operations", json=trade)
                    if started.status_code == 201:
                        break
                assert started.status_code == 201, started.text

    hook = hooks(server, store)
    hook.hq_serving = serving
    for symbol in (f"{H}-BUY", f"{H}-SELL"):
        server.add_ship(f"TESTER-W{symbol[-3:]}", symbol, status="DOCKED", fuel=0, fuel_capacity=0,
                        cargo_capacity=0, frame="FRAME_PROBE", role="SATELLITE")
    with on_loop():
        progress = await run_expand(options(tmp_path, require_earning=True), hook)

    assert progress.phase == ExpandPhase.DONE and set(progress.systems) == {H, A, B, C}
    assert progress.money["rate"] > 0 and progress.money["reserve"] > 0
