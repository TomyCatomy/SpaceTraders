"""Check 1: a feed that delivers nothing (pure)."""
from datetime import datetime

from scripts.startup.checks.facts import FeedFact
from scripts.startup.checks.finding import CheckThresholds, Finding, held, minutes


def judge_feeds(now: datetime, feeds: dict[str, FeedFact], state: dict, th: CheckThresholds) -> list[Finding]:
    """`state`: per label the units each operation had delivered and since when nothing new arrived. A label with no
    operation left in `feeds` is forgotten."""
    for label in [x for x in state if x not in feeds]:
        del state[label]
    findings = []
    for label, fact in feeds.items():
        entry = state.get(label)
        if entry is None:
            entry = state[label] = {"since": (fact.started or now).isoformat(), "units": {}}
        if any(units > entry["units"].get(op, 0) for op, units in fact.delivered.items()):
            entry["since"] = now.isoformat()
        entry["units"] = {op: max(units, entry["units"].get(op, 0)) for op, units in fact.delivered.items()}
        idle = held(entry, "since", now)
        if fact.active and idle >= (th.feed_extract_seconds if fact.extracts else th.feed_buy_seconds):
            cause = fact.why or ("check that the extraction mines it and diverts it here" if fact.extracts else
                                 "its loss cap may price out every seller, or its ship is stuck")
            findings.append(Finding(f"feed:{label}", f"{label} has delivered nothing for {minutes(idle)}: {cause}"))
    return findings
