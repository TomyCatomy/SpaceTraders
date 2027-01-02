"""summary.md: the numbers an analysis needs, short enough to read whole."""
from scripts.common.haul import gap_report
from scripts.trade_report.leftover import leftover_part
from scripts.trade_report.model import CLASSES, HAUL
from scripts.trade_report.stats import by_good, grouped, total

TOP = 10


def m(value: float) -> str:
    """Credits, short: 1.23M, 45k, 900."""
    for size, mark, digits in ((1e6, "M", 2), (1e3, "k", 0)):
        if abs(value) >= size:
            return f"{value / size:.{digits}f}{mark}"
    return f"{value:.0f}"


def table(head: str, rows: list[list]) -> list[str]:
    names = head.split("|")
    return ["| " + " | ".join(names) + " |", "|" + "---|" * len(names)] + \
        ["| " + " | ".join(str(c) for c in row) + " |" for row in rows] + [""]


def totals_part(data) -> list[str]:
    rows = []
    for cls in (*CLASSES, "all"):
        found = total([d for d in data.deals if cls in ("all", d.cls)], data.window.hours)
        rows.append([cls, found["trades"], m(found["net"]), m(found["median"]), found["losers"], m(found["lost"]),
                     found["ships"], m(found["per_ship_hour"]), m(found["fuel"]), m(found["jumps"])])
    return ["## Trading performance (completed trades and finished hauls only)", ""] + table(
        "class|trades|net|median|losers|lost|ships|net/ship-hour|fuel|jumps", rows) + [
        "Fuel is in no net. Pool net is before jumps; haul net already has its jumps taken off. Ship-hours are ships "
        "with a completion x the whole window (idle time included, ships without one left out). Haul fuel and jumps "
        "are counted only for hauls that recorded their orders.", ""]


def buckets_part(data) -> list[str]:
    rows = []
    for b in data.buckets:
        c = b["classes"]
        rows.append([f"{b['start']:%m-%d %H:%M}" + ("" if b["hours"] >= data.window.bucket - 0.01 else
                                                    f" ({b['hours']:.1f}h)")]
                    + [m(c[k]["net"]) for k in CLASSES] + [m(sum(c[k]["net"] for k in CLASSES))]
                    + [c[k]["ships"] for k in CLASSES] + [m(c[k]["per_ship_hour"]) for k in CLASSES]
                    + [sum(c[k]["losers"] for k in CLASSES)])
    return [f"## Per {data.window.bucket:g} h bucket (S shuttle pool, P freighter pool, H haul)", ""] + table(
        "from UTC|S net|P net|H net|total|S ships|P ships|H ships|S /sh-h|P /sh-h|H /sh-h|losers", rows)


def groups_part(title: str, head: str, rows: list[tuple]) -> list[str]:
    shown = rows if len(rows) <= 2 * TOP else rows[:TOP] + rows[-TOP:]
    note = [] if shown is rows else [f"Top and bottom {TOP} of {len(rows)}.", ""]
    return [f"## {title}", ""] + note + table(head, [[n, m(net), k, lost] for n, net, k, lost in shown])


def losses_part(data) -> list[str]:
    worst = sorted((d for d in data.deals if d.net < 0), key=lambda d: d.net)[:TOP]
    gone = sum(t["sale_revenue"] - t["buy_cost"] for t in data.abandoned)
    held = sum(t["buy_cost"] - t["sale_revenue"] for t in data.open_lots)
    return ["## Losses (worst completed)", ""] + table("at UTC|ship|class|good|buy -> sell|net|expected", [
        [f"{d.at:%m-%d %H:%M}", d.ship, d.cls, d.good, f"{d.buy} -> {d.sell}", m(d.net),
         "" if d.expected is None else m(d.expected)] for d in worst]) + [
        f"Not in trading performance: {len(data.abandoned)} pool lots abandoned in the window (left the hold without "
        f"a recorded sale), revenue less cost {m(gone)}. {len(data.open_lots)} pool lots still open at the copy, "
        f"{m(held)} of cost not yet recovered (current state, not the window's).", ""]


def hauls_part(data) -> list[str]:
    if data.record is None:
        return ["## Hauls", "", "No haul.json given: haul trips are NOT in any number here.", ""]
    trips = [h for h in data.hauls if not h.leftover]
    expected, actual = sum(h.expected for h in trips), sum(h.actual for h in trips)
    ratio = f"{actual / expected:.2f}" if expected else "n/a"
    return ["## Hauls: expected against actual", "", f"{len(trips)} hauls, expected {m(expected)}, actual "
            f"{m(actual)}, ratio {ratio}.", "",
            "The split by cause below covers ONLY the hauls that recorded a plan (its own totals differ):", "",
            "```", gap_report(trips), "```", ""] + leftover_part(data, m, table)


def credits_part(data) -> list[str]:
    found, other, jumps = data.credits
    total_change = sum(r["amount"] for r in data.ledger)
    lines = ["## Credits change (ledger, every movement once)", ""] + table(
        "category|credits", [[k, m(v)] for k, v in found.items()] + [["**total**", f"**{m(total_change)}**"]])
    lines += ["Trade rows here are cash flow (purchases of unsold cargo included), not completed net.", ""]
    for title, values in (("`other` by actor", other), ("jumps by actor", jumps)):
        top = sorted(values.items(), key=lambda p: p[1])[:8]
        lines += [f"{title}: " + (", ".join(f"{k} {m(v)}" for k, v in top) or "none"), ""]
    return lines


def caveats(data) -> list[str]:
    lines = ["## Not measured / caveats", "",
             "- Idle time, flight time and why a ship waited.",
             "- Causes of any change: the tables show what happened, not why.",
             "- Market prices and depth over the window; API request use.",
             "- Fuel and jump cost per pool trade is an even split among the ship's open trades."]
    if data.unknown_ships:
        lines.append(f"- {len(data.unknown_ships)} trading ships are no longer in the cache (sold or scrapped): "
                     "counted as shuttles unless they appear in haul.json.")
    if data.record and len(data.record.hauls) >= 2000 and data.record.hauls[0].finished_at > data.window.since:
        lines.append(f"- haul.json keeps 2000 hauls: none before {data.record.hauls[0].finished_at:%m-%d %H:%M}.")
    return lines + [""]


def render(data, charts: list[str]) -> str:
    w = data.window
    lines = ["# Trade report", "", f"Window {w.since:%Y-%m-%d %H:%M} to {w.until:%Y-%m-%d %H:%M} UTC "
             f"({w.hours:.1f} h). Credits: M = million.", "", "Charts: " + ", ".join(charts), ""]
    lines += totals_part(data) + buckets_part(data)
    lines += groups_part("Net by sale system, pool trades and hauls", "system|net|trades|losers",
                         grouped(data.deals, lambda d: d.system))
    lines += groups_part("Net by good (haul goods without jumps; A+B: a haul with no per-good record)",
                         "good|net|sales|losers",
                         by_good(data.deals, data.hauls))
    if any(d.cls == HAUL for d in data.deals):
        lines += groups_part("Net by haul ship", "ship|net|hauls|losers",
                             grouped([d for d in data.deals if d.cls == HAUL], lambda d: d.ship))
    return "\n".join(lines + losses_part(data) + hauls_part(data) + credits_part(data) + caveats(data))
