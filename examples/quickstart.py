"""Log in (or register a new agent), then print the agent, its ships and its contracts.

Run from the repository root:

    SPACETRADERS_AGENT_TOKEN=... python examples/quickstart.py
    SPACETRADERS_ACCOUNT_TOKEN=... SPACETRADERS_FACTION=COSMIC python examples/quickstart.py   # registers an agent

When a new agent is registered, its token is printed: keep it in SPACETRADERS_AGENT_TOKEN for the next run.
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from client import Client  # noqa: E402


async def main() -> None:
    async with await Client.get_client(auth_token=os.environ.get("SPACETRADERS_AGENT_TOKEN"),
                                       account_token=os.environ.get("SPACETRADERS_ACCOUNT_TOKEN"),
                                       faction=os.environ.get("SPACETRADERS_FACTION")) as client:
        if client.registration is not None:
            print(f"Registered a new agent. Save its token:\nSPACETRADERS_AGENT_TOKEN={client.token}\n")

        agent = await client.agent.get_my_agent()
        print(f"{agent.symbol}: {agent.credits} credits, HQ {agent.headquarters}")

        for ship in await client.fleet.list_ships():
            nav = ship.nav
            print(f"  {ship.symbol} ({ship.registration.role}) {nav.status} at {nav.waypointSymbol}, "
                  f"fuel {ship.fuel.current}/{ship.fuel.capacity}, cargo {ship.cargo.units}/{ship.cargo.capacity}")

        for contract in await client.contracts.list_contracts():
            goods = ", ".join(f"{d.unitsFulfilled}/{d.unitsRequired} {d.tradeSymbol} to {d.destinationSymbol}"
                              for d in contract.terms.deliver or [])
            state = "fulfilled" if contract.fulfilled else "accepted" if contract.accepted else "open"
            print(f"  contract {contract.id} [{state}]: {goods}")


if __name__ == "__main__":
    asyncio.run(main())
