"""Helpers of the startup kill-and-resume tests: run a controller until a condition, kill it, and look at the store."""
import asyncio
import json

from sqlalchemy import select, update

from runtime.store import ActorRow, StateStore


async def killed_when(condition, run_startup, run, hooks) -> None:
    """Run `run_startup(run, hooks)` until `condition()` holds, then kill the process (cancel everything mid-flight)."""
    task = asyncio.create_task(run_startup(run, hooks))
    while not task.done() and not condition():
        await asyncio.sleep(0.01)
    assert not task.done(), "the run ended before the kill"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def fleet_types(server) -> dict[str, int]:
    out: dict[str, int] = {}
    for ship in server.ships.values():
        key = ship.frame if not ship.mounts else ship.mounts[0]
        out[key] = out.get(key, 0) + 1
    return out


def shuttles(server) -> int:
    return sum(1 for ship in server.ships.values() if ship.frame == "FRAME_SHUTTLE")


def trade_pools(store: StateStore) -> list:
    return [s for s in store.load() if s.kind == "multi_ship" and s.template.kind == "trade" and not s.finished]


def dispatcher_policy(store: StateStore) -> dict:
    return next(s for s in store.load() if s.kind == "dispatcher").policy.model_dump(mode="json")


def write_legacy_policy(store: StateStore) -> list[dict]:
    """Rewrite the stored dispatcher's rules into the form runs stored before the automation rules existed (`job`,
    `roles`, `frames`, `ships`, `params`: no id, no `match` / `do`), as a live store still holds them."""
    with store.engine.begin() as connection:
        row = connection.execute(select(ActorRow.actor_id, ActorRow.state).where(ActorRow.kind == "dispatcher")).one()
        state = json.loads(row.state)
        old = [{"job": r["do"]["start"]["kind"], "params": r["do"]["start"]["params"],
                **{k: v for k, v in r["match"].items() if k in ("roles", "frames", "ships")}}
               for r in state["policy"]["rules"]]
        state["policy"]["rules"] = old
        connection.execute(update(ActorRow).where(ActorRow.actor_id == row.actor_id).values(state=json.dumps(state)))
    return old
