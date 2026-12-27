"""The command ship on a FakeServer: the script gives it contracts, and a killed run adds nothing twice."""
from support.expand import hooks, options, world
from support.explore import H, market
from support.startup_kill import killed_when

from runtime.store import StateStore
from scripts.expand import ExpandProgress, run_expand

SHIP = "TESTER-1"


def contracting():
    server = world()
    server.add_waypoint(f"{H}-BUY", 10, 0)
    server.add_good(f"{H}-BUY", "COPPER", "EXPORT", price=100, volume=40)
    server.add_ship(SHIP, market(H), status="DOCKED", cargo_capacity=40, fuel=400, fuel_capacity=400,
                    role="COMMAND")
    for n in range(20):
        server.contract(f"C{n}", ("COPPER", market(H), 40), offer=True, on_accepted=10_000, on_fulfilled=50_000)
    return server


def rules(store) -> list:
    dispatcher = next(s for s in store.load() if s.kind == "dispatcher")
    return [r for r in dispatcher.policy.rules if "contract" in r.kinds()]


def fulfilled(server) -> int:
    return sum(c.fulfilled for c in server.contracts.values())


async def test_the_command_ship_runs_contracts_and_a_kill_adds_one_rule_only(tmp_path):
    server, store = contracting(), StateStore.in_memory()
    run = options(tmp_path, settle_seconds=10_000_000.0, trade=False, command_choice=True)
    await killed_when(lambda: fulfilled(server) >= 1, run_expand, run, hooks(server, store), server)
    done = fulfilled(server)
    await killed_when(lambda: fulfilled(server) > done, run_expand, run, hooks(server, store), server)

    assert [r.id for r in rules(store)] == ["expand-contract"]
    saved = ExpandProgress.model_validate_json(run.report.read_text())
    assert saved.command_mode == "contract"
    assert len([d for d in saved.decisions if d.key == "command:rule"]) == 1
