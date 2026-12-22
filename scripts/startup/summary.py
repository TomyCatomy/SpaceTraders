"""The markdown summary of a run (next to the JSON report): milestones with times, credits over time, the fleet."""
from datetime import datetime
from pathlib import Path

from scripts.startup.progress import Progress

MAX_CREDIT_ROWS = 40


def _elapsed(start: datetime | None, at: datetime) -> str:
    if start is None:
        return "?"
    minutes = int((at - start).total_seconds() // 60)
    return f"{minutes // 60}h{minutes % 60:02d}"


def _command(progress: Progress) -> str:
    """What the command ship does (contracts or trading, choice.py) and the contract rate that choice last measured."""
    rate = "not measured" if progress.contract_rate is None else f"{progress.contract_rate:,.0f}/h net"
    since = "" if progress.command_mode_at is None else f" since {progress.command_mode_at:%H:%M}"
    return f"- Command ship: **{progress.command_mode}**{since}; contracts last measured {rate}"


def _gate_data(progress: Progress) -> list[str]:
    """The latest data-log row per maker good (the full series is `data` in the JSON report)."""
    latest = {row.good: row for row in progress.data}
    if not latest:
        return []
    rows = [f"| {r.good} | {r.market} | {r.supply} | {r.activity} | {r.price} | {r.remaining} | {r.frozen} |"
            for r in latest.values()]
    return ["", f"## Gate makers (latest of {len(progress.data)} rows)", "",
            "| Good | Market | Supply | Activity | Price | Missing | Frozen |", "|---|---|---|---|---|---|---|", *rows]


def summary(progress: Progress) -> str:
    start = progress.started_at
    lines = [f"# Startup run: {progress.agent}", "",
             f"- Faction {progress.faction}; target {progress.target_credits:,} credits; phase **{progress.phase}**;"
             f" process starts {progress.runs}",
             f"- Started {start}; finished {progress.finished_at or '-'}"
             + (f" (after {_elapsed(start, progress.finished_at)})" if progress.finished_at else ""),
             f"- Token file {progress.token_file}; database {progress.db}",
             _command(progress), "",
             "## Milestones", "", "| Milestone | At | Since start |", "|---|---|---|"]
    lines += [f"| {name} | {at:%Y-%m-%d %H:%M:%S} | {_elapsed(start, at)} |"
              for name, at in sorted(progress.milestones.items(), key=lambda item: item[1])]
    lines += ["", "## Credits", "", "| At | Since start | Credits |", "|---|---|---|"]
    step = max(1, len(progress.credits) // MAX_CREDIT_ROWS)
    rows = progress.credits[::step]
    if progress.credits and rows[-1] != progress.credits[-1]:
        rows.append(progress.credits[-1])
    lines += [f"| {at:%H:%M} | {_elapsed(start, at)} | {credits:,} |" for at, credits in rows]
    lines += ["", "## Fleet", ""] + [f"- {cls}: {len(ships)} ({', '.join(ships)})"
                                     for cls, ships in sorted(progress.fleet.items())]
    lines += _gate_data(progress)
    failed = [d for d in progress.decisions if d.ok is False]
    lines += ["", f"## Decisions: {len(progress.decisions)} ({len(failed)} failed commands)", ""]
    lines += [f"- {d.at:%H:%M:%S} [{d.phase}] {d.text}" + (f" FAILED: {d.error}" if d.ok is False else "")
              for d in progress.decisions if not d.text.startswith("wait:")][-60:]
    return "\n".join(lines) + "\n"


def write_summary(progress: Progress, path: Path) -> None:
    path.write_text(summary(progress))
