"""Shared helpers of the leases tests."""
from runtime.leases import ship_lease

S1, S2 = ship_lease("SHIP-1"), ship_lease("SHIP-2")
