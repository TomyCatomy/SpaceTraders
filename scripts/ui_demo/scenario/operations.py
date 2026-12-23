"""The running operations: name -> operation id."""
from actors.dispatcher import Dispatcher
from scripts.ui_demo.scenario.commands import command, start
from scripts.ui_demo.world import AGENT, HOME, OTHER, RESTRICTED


def _ship(*suffixes: str) -> list[str]:
    return [f"{AGENT}-{s}" for s in suffixes]


def _wp(name: str, system: str = HOME) -> str:
    return f"{system}-{name}"


async def start_operations(d: Dispatcher) -> dict[str, str]:
    ids = {"contract": await start(d, "contract", {"command": _ship("1"), "buyer": _ship("12")}, {"borrow": 0},
                                   "Contract run"),
           "trade": await start(d, "trade", {"ship": _ship("F", "10", "11")}, {"credit_reserve": 400_000},
                                "Inner system trade", ["income"]),
           "extraction": await _extraction(d),
           "scout": await start(d, "scout", {"probe": _ship("2", "3", "4")}, {"refresh": 600}, "KV42 market watch"),
           "scout_far": await start(d, "scout", {"probe": _ship("19")}, {"refresh": 900}, "ZQ7 market watch"),
           "gate": await start(d, "gate", {"buyer": _ship("13", "14")}, {"credit_reserve": 600_000, "borrow": 0},
                               "KV42 jump gate")}
    await _stationed(d, ids)
    ids["supply"] = await start(d, "supply_market", {"command": _ship("17")},
                                {"market": _wp("C39"), "good": "MACHINERY", "units": 200, "borrow": 0,
                                 "max_loss_per_unit": 50}, "Supply C39 with machinery")
    await command(d, "pause", actor_id=ids["supply"])
    ids["failing"] = await start(d, "station", {"ship": _ship("18")}, {"waypoint": RESTRICTED},
                                 "Survey post at XC3")
    return ids


async def _extraction(d: Dispatcher) -> str:
    mine = [{"ship": s, "site": _wp("H53")} for s in _ship("7", "8", "9")]
    siphon = [{"ship": s, "site": _wp("F48"), "mode": "SIPHON"} for s in _ship("A", "B")]
    sites = [{"waypoint": _wp("H53"), "mode": "MINE"}, {"waypoint": _wp("F48"), "mode": "SIPHON", "sale": "here"}]
    roles = {"extractor": mine + siphon, "store": [{"ship": _ship("D")[0], "site": _wp("H53")}],
             "surveyor": [{"ship": _ship("C")[0], "site": _wp("H53")}], "transport": _ship("E")}
    return await start(d, "extraction", roles, {"sites": sites}, "H53 ore and F48 gas", ["income"])


async def _stationed(d: Dispatcher, ids: dict[str, str]) -> None:
    for name, suffix, waypoint, title in (("yard_a2", "5", _wp("A2"), "Shipyard watch A2"),
                                          ("yard_c40", "6", _wp("C40"), "Shipyard watch C40"),
                                          ("depot", "1A", _wp("B2", OTHER), "ZQ7 standby")):
        ids[name] = await start(d, "station", {"ship": _ship(suffix)}, {"waypoint": waypoint, "stay": True}, title)
