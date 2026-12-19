"""Diversion fixtures of the extraction tests: a claim on a good and a world with a contract for it."""
from actors.extraction.diversion import Diversion
from support.extraction import A1, LATER, T0, world

OP = "EX1"


def claim(good="IRON_ORE", units=8, holder=OP, until=T0 + LATER * 24, **kw) -> Diversion:
    return Diversion(holder=holder, contract_id="C1", good=good, units=units, until=until, **kw)


def contract_world(good="IRON_ORE", dest=A1, units=8):
    server = world()
    server.contract("C1", (good, dest, units), accepted=True)
    return server
