"""The whole scenario, once the dispatcher has seen the fleet."""
from actors.dispatcher import Dispatcher
from runtime.supervisor import Supervisor
from scripts.ui_demo.scenario.commands import first_scan
from scripts.ui_demo.scenario.extras import add_extras
from scripts.ui_demo.scenario.operations import start_operations

FLEET = 27


async def run_scenario(supervisor: Supervisor, dispatcher: Dispatcher) -> dict[str, str]:
    await first_scan(dispatcher, FLEET)
    ids = await start_operations(dispatcher)
    await add_extras(dispatcher, ids)
    return ids
