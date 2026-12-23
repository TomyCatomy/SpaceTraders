"""Finished operations for the history, and an earlier start for the running ones."""
from datetime import datetime, timedelta

from actors.dispatcher.policy import DispatcherState
from actors.operations.record import HistoryEntry, Operation, OperationStatus, Outcome
from runtime.state.members import Member
from scripts.ui_demo.world import AGENT

# id, kind, actor kind, title, started hours ago, lasted hours, status, reason, ship suffixes
PAST = [
    ("h-contract-1", "contract", "contract_plan", "Contract: 120 FOOD to A4", 41, 3.5, "done", None, ["1", "12"]),
    ("h-contract-2", "contract", "contract_plan", "Contract: 90 IRON to C40", 29, 2.2, "done", None, ["1", "12"]),
    ("h-trade-1", "trade", "trade", "Outer ring trade", 36, 13, "stopped", "stopped by the operator", ["10"]),
    ("h-extract-1", "extraction", "extraction", "E46 ore trial", 27, 5, "stopped", "stopped by the operator", ["7"]),
    ("h-survey-1", "survey", "survey", "Survey H53", 22, 0.6, "done", None, ["C"]),
    ("h-supply-1", "supply_market", "supply_market", "Supply A2 with iron ore", 19, 1.4, "done", None, ["17"]),
    ("h-contract-3", "contract", "contract_plan", "Contract: 200 COPPER to F50", 15, 4.1, "done", None, ["1", "12"]),
    ("h-station-1", "station", "station", "Ferry 16 to J60", 30, 0.3, "failed", "insufficient fuel", ["16"]),
]
# running operation -> hours it has been running
AGE = {"contract": 1.3, "trade": 22, "extraction": 17, "scout": 40, "scout_far": 30, "gate": 9, "yard_a2": 40,
       "yard_c40": 33, "depot": 28, "supply": 3}


def _record(now: datetime, id, kind, actor_kind, title, ago, hours, status, reason, ships) -> Operation:
    started, finished = now - timedelta(hours=ago), now - timedelta(hours=ago - hours)
    ended = OperationStatus(status)
    history = [HistoryEntry(at=started, event="started", status=OperationStatus.RUNNING),
               HistoryEntry(at=finished, event="finished", status=ended, note=reason)]
    return Operation(id=id, kind=kind, actor_kind=actor_kind, title=title, status=ended, status_since=finished,
                     started_at=started, finished_at=finished, outcome=Outcome(status=ended, reason=reason),
                     members=[Member(ship=f"{AGENT}-{s}", role="ship") for s in ships], history=history)


def records_change(now: datetime, operations: dict[str, str]):
    """The dispatcher change that adds the past records and backdates the running ones."""
    def change(d: DispatcherState) -> None:
        for spec in PAST:
            d.operations[spec[0]] = _record(now, *spec)
        for name, hours in AGE.items():
            record = d.operations.get(operations[name])
            if record is None:
                continue
            at = now - timedelta(hours=hours)
            history = [h.model_copy(update={"at": at}) if h.event == "started" else h for h in record.history]
            d.operations[record.id] = record.model_copy(update={"started_at": at, "history": history})
    return change
