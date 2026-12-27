"""The markdown summary next to the JSON report."""
from scripts.common.progress import elapsed
from scripts.expand.progress import ExpandProgress

USABLE = """## What earns in the systems, and what does not yet

- Trading inside each system with a paying route: one trade pool a system, sized from its completed rounds. A trader
  comes from a spare hauler jumped in, else is bought where price plus the way there is lowest, if it pays back.
- Scouting: the exploration keeps their prices fresh (while HQ runs).

Not done by this script:

- Trade across a jump, contracts, extraction, surveys and market supply in another system.
- Probes the exploration bought stay held after it is stopped (`POST /fleet/ships/release`)."""


def _invest(progress: ExpandProgress) -> str:
    g = progress.growth
    cut = f"; shuttles and contracts ended {g.cut_at:%H:%M}, the command ship is idle" if g.cut_at else ""
    return f"- Investing: {g.mode}{f' ({g.reason})' if g.reason else ''}{cut}"


def summary(progress: ExpandProgress) -> str:
    start = progress.started_at
    money = ", ".join(f"{k} {v:,.0f}" for k, v in progress.money.items())
    lines = [f"# Expand run: {progress.agent}", "",
             f"- Phase **{progress.phase}**; process starts {progress.runs}; started {start}",
             f"- Exploration {progress.operation_id or '-'}; probes {', '.join(progress.probes) or '-'}",
             f"- Latest measures: {money or '-'}",
             f"- Price tiers: {progress.tiers or '-'}", f"- Waterline: {progress.waterline or '-'}",
             _invest(progress), "",
             "## Systems", "", "| System | Jumps | Read | Markets | Asteroids | Gas giants | Ships sold |",
             "|---|---|---|---|---|---|---|"]
    lines += [f"| {name} | {s.depth} | {'yes' if s.read else 'no'} | {s.markets} | {s.asteroids} | {s.gas_giants} "
              f"| {', '.join(s.shipyards) or '-'} |"
              for name, s in sorted(progress.systems.items(), key=lambda item: (item[1].depth, item[0]))]
    lines += ["", "## Trading (best route for one trader, credits/h; pool size wanted)", ""]
    lines += [f"- {name}: {m.quote:,}/h, size {m.size if m.size is not None else '-'}"
              for name, m in sorted(progress.markets.items())] or ["- none yet"]
    lines += ["", "## Best trade routes between systems (cached prices)", ""]
    lines += [f"- {route}" for route in progress.routes] or ["- none priced"]
    lines += ["", USABLE, "", "## Milestones", ""]
    lines += [f"- {elapsed(start, at)} {name}" for name, at in sorted(progress.milestones.items(), key=lambda i: i[1])]
    lines += ["", f"## Decisions: {len(progress.decisions)}", ""]
    lines += [f"- {d.at:%H:%M:%S} [{d.phase}] {d.text}" + (f" FAILED: {d.error}" if d.ok is False else "")
              for d in progress.decisions[-60:]]
    return "\n".join(lines) + "\n"
