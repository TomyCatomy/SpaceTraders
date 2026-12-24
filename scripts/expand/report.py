"""The markdown summary next to the JSON report."""
from scripts.common.progress import elapsed
from scripts.expand.progress import ExpandProgress

USABLE = """## What the systems can be used for today

- Scouting: the exploration keeps their prices fresh (while HQ runs).
- Trading: a `trade` operation started with `cross_system: true` also trades with the systems its ships' gate links
  (one jump, about 5,000 credits each). Running pools cannot switch it on: start one by hand.
- Ships: `buy_ships` can send a ship through the gates to a shipyard in another system.
- Contracts: a contract may divert an extraction already running in another system.

Not yet, unless done by hand:

- Nothing starts extraction, surveys, market supply or contracts in another system, and nothing moves ships there.
- Trade plans reach one jump, not two or more.
- Nothing weighs what a system would earn: exploring is paced by money, not by expected return.
- Probes the exploration bought stay held after it is stopped (`POST /fleet/ships/release`)."""


def summary(progress: ExpandProgress) -> str:
    start = progress.started_at
    money = ", ".join(f"{k} {v:,.0f}" for k, v in progress.money.items())
    lines = [f"# Expand run: {progress.agent}", "",
             f"- Phase **{progress.phase}**; process starts {progress.runs}; started {start}",
             f"- Exploration {progress.operation_id or '-'}; probes {', '.join(progress.probes) or '-'}",
             f"- Latest measures: {money or '-'}", "",
             "## Systems", "", "| System | Jumps | Read | Markets | Asteroids | Gas giants | Ships sold |",
             "|---|---|---|---|---|---|---|"]
    lines += [f"| {name} | {s.depth} | {'yes' if s.read else 'no'} | {s.markets} | {s.asteroids} | {s.gas_giants} "
              f"| {', '.join(s.shipyards) or '-'} |"
              for name, s in sorted(progress.systems.items(), key=lambda item: (item[1].depth, item[0]))]
    lines += ["", "## Best trade routes between systems (cached prices)", ""]
    lines += [f"- {route}" for route in progress.routes] or ["- none priced"]
    lines += ["", USABLE, "", "## Milestones", ""]
    lines += [f"- {elapsed(start, at)} {name}" for name, at in sorted(progress.milestones.items(), key=lambda i: i[1])]
    lines += ["", f"## Decisions: {len(progress.decisions)}", ""]
    lines += [f"- {d.at:%H:%M:%S} [{d.phase}] {d.text}" + (f" FAILED: {d.error}" if d.ok is False else "")
              for d in progress.decisions[-60:]]
    return "\n".join(lines) + "\n"
