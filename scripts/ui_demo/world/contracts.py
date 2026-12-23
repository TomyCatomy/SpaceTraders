"""The open contract (part delivered) and the offers negotiation hands out after it."""
from datetime import timedelta

from scripts.ui_demo.world.geography import HOME

OFFERS = [("EQUIPMENT", "G52", 120), ("FOOD", "A4", 90), ("IRON", "C40", 240), ("FABRICS", "D43", 160),
          ("ELECTRONICS", "A1", 100), ("PLASTICS", "D43", 200), ("COPPER", "F50", 180)]


def add_contracts(server) -> None:
    now = server.clock.now()
    current = server.contract("cmf7kq2h90001", ("QUARTZ_SAND", f"{HOME}-B7", 6000), accepted=True, on_accepted=96_000,
                              on_fulfilled=560_000, deadline=now + timedelta(days=5))
    current.terms[0].fulfilled = 1720  # large: it takes hours to finish
    for n, (good, dest, units) in enumerate(OFFERS * 4, 2):
        server.contract(f"cmf7kq2h9{n:04d}", (good, f"{HOME}-{dest}", units), offer=True, on_accepted=36_000,
                        on_fulfilled=184_000, deadline=now + timedelta(days=7),
                        deadline_to_accept=now + timedelta(days=2))
