"""Load everything for a window and write the output directory."""
import csv
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from scripts.trade_report import sources
from scripts.trade_report.charts import draw
from scripts.trade_report.credits import split
from scripts.trade_report.model import HAUL, POOL, SHUTTLE, Deal, Window, parse_time
from scripts.trade_report.stats import per_bucket
from scripts.trade_report.summary import render


@dataclass
class Data:
    window: Window
    deals: list[Deal]
    hauls: list  # the hauler's finished hauls in the window
    record: object  # its State, or None
    ledger: list[dict]
    credits: tuple
    abandoned: list[dict]  # pool lots closed in the window without selling everything
    open_lots: list[dict]  # pool lots not closed when the copy was taken
    unknown_ships: set[str]  # traded, no longer in the cache: counted as shuttles unless they haul
    buckets: list[dict]


def pool_deal(trade: dict, large: set[str]) -> Deal:
    return Deal(parse_time(trade["closed_at"]), trade["ship"], POOL if trade["ship"] in large else SHUTTLE,
                trade["good"], trade["buy_waypoint"], trade["sell_waypoint"], trade["buy_cost"],
                trade["sale_revenue"], trade["net"], fuel=trade["fuel_cost"], jumps=trade["jump_cost"])


def haul_deal(haul) -> Deal:
    got = haul.traded
    cost = sum(d.money for d in got.bought.values()) if got else 0
    revenue = sum(d.money for d in got.sold.values()) if got else 0
    return Deal(haul.finished_at, haul.ship, HAUL, "+".join(haul.goods), haul.buy, haul.sell, cost, revenue,
                haul.actual, haul.expected, got.fuel_spend if got else 0, got.jump_spend if got else 0)


def load(db: Path, haul: Path | None, window: Window, work: Path) -> Data:
    main = sources.copy_db(db, work)
    log, record = sources.trade_log(main), sources.haul_record(haul, window.until)
    large, known = sources.freighters(main)
    hauls = [h for h in record.hauls if h.finished_at in window] if record else []
    large |= {h.ship for h in record.hauls} if record else set()
    closed = [t for t in log if t["closed_at"] and parse_time(t["closed_at"]) in window]
    deals = sorted([pool_deal(t, large) for t in closed if t["stage"] == "completed"]
                   + [haul_deal(h) for h in hauls], key=lambda d: (d.at, d.ship))
    rows = sources.ledger(main, window)
    return Data(window, deals, hauls, record, rows, split(rows, record),
                [t for t in closed if t["stage"] == "abandoned"],
                [t for t in log if t["closed_at"] is None and t["opened_at"]],
                {d.ship for d in deals} - known, per_bucket(deals, window))


def write_csv(path: Path, names: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, names)
        writer.writeheader()
        writer.writerows(rows)


def build(db: Path, haul: Path | None, window: Window, out: Path) -> Data:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as work:
        data = load(db, haul, window, Path(work))
    write_csv(out / "trades.csv", [f.name for f in fields(Deal)], [asdict(d) for d in data.deals])
    write_csv(out / "ledger.csv", ["at", "kind", "amount", "ship", "good", "units", "waypoint", "actor_kind", "source"],
              data.ledger)
    names = ["start", "hours", "class", "net", "trades", "ships", "per_ship_hour", "losers", "lost"]
    write_csv(out / "buckets.csv", names, [
        {"start": b["start"], "hours": b["hours"], "class": cls, **{k: found[k] for k in names[3:]}}
        for b in data.buckets for cls, found in b["classes"].items()])
    charts = draw(data, out)
    (out / "summary.md").write_text(render(data, charts))
    return data
