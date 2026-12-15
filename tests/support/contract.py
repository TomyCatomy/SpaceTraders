"""Shared helpers of the FulfillContract tests."""
from actors.contract import ContractState
from actors.supply import DirectTradeSupplierState
from harness.fake_server import FakeServer
from runtime.store import StateStore

A1, S1, S2, D4 = "X1-TEST-A1", "X1-TEST-S1", "X1-TEST-S2", "X1-TEST-D4"


def world(units: int = 70, accepted: bool = True, ships: int = 2, price_step: int = 0, drift: int = 0) -> FakeServer:
    """
    A1 (start) -- S1 (30, 0) exports IRON_ORE at 40, 15 per transaction -- D4 (60, 0), where contract C1 wants
    `units` of it. S2 (0, 50) exports COPPER_ORE. Every waypoint sells fuel; SHIP-1, SHIP-2, ... (40-unit holds)
    wait at A1. IRON_ORE at S1 rises by `price_step` a purchase and moves by `drift` every 10 minutes.
    """
    server = FakeServer(credits=100_000)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(S1, 30, 0)
    server.add_waypoint(S2, 0, 50)
    server.add_waypoint(D4, 60, 0)
    server.add_good(S1, "IRON_ORE", "EXPORT", price=40, volume=15, price_step=price_step, drift=drift)
    server.add_good(S2, "COPPER_ORE", "EXPORT", price=20, volume=15)
    server.add_good(D4, "IRON_ORE", "IMPORT", price=90, volume=15)
    for n in range(1, ships + 1):
        server.add_ship(f"SHIP-{n}", A1)
    server.contract("C1", ("IRON_ORE", D4, units), accepted=accepted)
    return server


def trader(ship: str = "SHIP-1", good: str = "IRON_ORE", market: str = S1, **kwargs) -> DirectTradeSupplierState:
    return DirectTradeSupplierState(good=good, ship=ship, market=market, **kwargs)


def order(*suppliers: DirectTradeSupplierState, **kwargs) -> ContractState:
    return ContractState(contract_id="C1", suppliers=list(suppliers or [trader()]), **kwargs)


def batches(store: StateStore, final: ContractState) -> list:
    """The supply batches (the wind-down batches left out: see `terminations`)."""
    return [b for b in children(store, final) if b.actor_id not in final.terminated]


def terminations(store: StateStore, final: ContractState) -> list:
    return [b for b in children(store, final) if b.actor_id in final.terminated]


def children(store: StateStore, final: ContractState) -> list:
    return [store.get(c) for c in store.children_of(final.actor_id)]
