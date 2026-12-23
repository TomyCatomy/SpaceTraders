"""A held ship, a slow ship order (its buyer drifts to the yard), the trade pool's target and the automation rules."""
from actors.dispatcher import Dispatcher
from scripts.ui_demo.scenario.commands import command
from scripts.ui_demo.world import AGENT, HOME

RULES = [
    {"id": "probes", "name": "New probes join the market watch", "match": {"roles": ["SATELLITE"]},
     "do": {"join": {"kind": "scout", "same_system": True}, "else_start": {"kind": "scout", "pool": True}}},
    {"id": "haulers", "name": "Idle light haulers trade", "match": {"frames": ["FRAME_LIGHT_FREIGHTER"]},
     "do": {"join": {"kind": "trade"}}, "limits": {"max_members": 6}},
    {"id": "drones", "name": "Idle drones mine at H53", "enabled": False, "match": {"roles": ["EXCAVATOR"]},
     "do": {"join": {"kind": "extraction", "role": "extractor"}}},
    {"id": "reserve", "name": "Keep the shuttle 15 in reserve", "match": {"ships": [f"{AGENT}-15"]},
     "do": {"hold": True}},
]


async def add_extras(d: Dispatcher, ids: dict[str, str]) -> None:
    await command(d, "hold_ships", ships=[f"{AGENT}-15"])
    await command(d, "buy_ships", ship_type="SHIP_EXPLORER", shipyard=f"{HOME}-J60", ship=f"{AGENT}-1B",
                  then={"hold": True})
    await command(d, "update_operation", operation_id=ids["trade"], target={"ships": 5})
    for rule in RULES:
        await command(d, "add_rule", rule=rule)
