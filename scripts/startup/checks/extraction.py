"""Check 4: a miner, siphon or surveyor that produces nothing (pure)."""
from datetime import datetime

from scripts.startup.checks.facts import ExtractorFact
from scripts.startup.checks.finding import CheckThresholds, Finding, held, minutes


def patience(flight: float | None, th: CheckThresholds) -> float:
    if flight is None:
        return th.unknown_flight_seconds
    return max(th.work_seconds, flight * th.flight_factor + th.flight_grace)


def judge_extractors(now: datetime, ships: dict[str, ExtractorFact], state: dict,
                     th: CheckThresholds) -> list[Finding]:
    """`state`: per ship its site, the last marks, since when nothing new, and the longest flight seen since then (a
    ship nearer its site does not get less patience half way)."""
    for ship in [s for s in state if s not in ships]:
        del state[ship]
    findings = []
    for ship, fact in ships.items():
        entry = state.get(ship)
        new = entry is None or entry["site"] != fact.site or set(fact.marks) - set(entry["marks"])
        if new or fact.idle_ok:
            entry = state[ship] = {"site": fact.site, "flight": fact.flight}
        entry["marks"] = list(fact.marks)
        entry["flight"] = max((f for f in (entry["flight"], fact.flight) if f is not None), default=None)
        idle = held(entry, "since", now)
        if not fact.idle_ok and idle >= patience(entry["flight"], th):
            flight = "unknown" if entry["flight"] is None else minutes(entry["flight"])
            findings.append(Finding(f"extraction:{ship}",
                                    f"{fact.role} {ship} at {fact.site} has produced nothing for {minutes(idle)} "
                                    f"(flight there: {flight}): {fact.why}"))
    return findings
