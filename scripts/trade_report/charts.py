"""The PNGs: one y axis each, a legend wherever there are two series or more."""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib import dates, pyplot, ticker  # noqa: E402

from scripts.trade_report.model import CLASSES  # noqa: E402

COLORS = dict(zip(CLASSES, ("#257de0", "#f47230", "#00b894")))
UP, DOWN, INK, GRID = "#257de0", "#f47230", "#191919", "#e4e4e4"


def millions(value, _=None) -> str:
    if abs(value) >= 1e6:
        return f"{value / 1e6:g}M"
    return f"{value / 1e3:g}k" if abs(value) >= 1e3 else f"{value:g}"


def short(value: float) -> str:
    """A bar's label: three digits, not every one."""
    for size, mark in ((1e6, "M"), (1e3, "k")):
        if abs(value) >= size:
            return f"{value / size:.3g}{mark}"
    return f"{value:g}"


def present(data) -> list[str]:
    """The classes with anything to show."""
    return [cls for cls in CLASSES if any(d.cls == cls for d in data.deals)]


def _figure(title: str):
    figure, axis = pyplot.subplots(figsize=(11, 4.8), dpi=110)
    axis.set_title(title, loc="left", color=INK, fontsize=12)
    axis.grid(axis="y", color=GRID, linewidth=0.8)
    axis.set_axisbelow(True)
    axis.spines[["top", "right"]].set_visible(False)
    return figure, axis


def _save(figure, axis, path: Path, legend: bool = True, times: bool = True) -> str:
    if times:
        axis.xaxis.set_major_formatter(dates.DateFormatter("%d %H:%M"))
        axis.set_xlabel("bucket start (UTC)")
    if legend and axis.get_legend_handles_labels()[0]:
        axis.legend(frameon=False, loc="upper left", bbox_to_anchor=(0, -0.14), ncols=3)
    figure.savefig(path, bbox_inches="tight")
    pyplot.close(figure)
    return path.name


def profit(data, out: Path) -> str:
    figure, axis = _figure("Completed trade net per bucket, credits (last bar may cover less time)")
    starts = [b["start"] for b in data.buckets]
    widths = [b["hours"] / 24 * 0.9 for b in data.buckets]
    up, down = [0] * len(starts), [0] * len(starts)
    for cls in present(data):
        values = [b["classes"][cls]["net"] for b in data.buckets]
        base = [up[i] if v >= 0 else down[i] for i, v in enumerate(values)]
        axis.bar(starts, values, widths, bottom=base, color=COLORS[cls], label=cls, align="edge",
                 edgecolor="white", linewidth=1)
        up = [u + max(v, 0) for u, v in zip(up, values)]
        down = [d + min(v, 0) for d, v in zip(down, values)]
    axis.yaxis.set_major_formatter(ticker.FuncFormatter(millions))
    return _save(figure, axis, out / "profit.png")


def lines(data, out: Path, key: str, title: str, name: str) -> str:
    figure, axis = _figure(title)
    starts = [b["start"] for b in data.buckets]
    for cls in present(data):
        values = [b["classes"][cls][key] if b["classes"][cls]["trades"] else float("nan") for b in data.buckets]
        axis.plot(starts, values, color=COLORS[cls], label=cls, linewidth=2, marker="o", markersize=4)
    axis.set_ylim(bottom=min(0, axis.get_ylim()[0]))
    if key == "ships":
        axis.yaxis.set_major_locator(ticker.MaxNLocator(integer=True))
    axis.yaxis.set_major_formatter(ticker.FuncFormatter(millions))
    return _save(figure, axis, out / name)


def haul_plan(data, out: Path) -> str:
    figure, axis = _figure("Hauls: expected and actual net per bucket, credits")
    starts = [b["start"] for b in data.buckets]
    for key, label, color in (("expected", "expected", DOWN), ("net", "actual", UP)):
        values = [0] * len(starts)
        for haul in (d for d in data.deals if d.expected is not None):
            values[data.window.index(haul.at)] += getattr(haul, key)
        axis.plot(starts, values, color=color, label=label, linewidth=2, marker="o", markersize=4)
    axis.yaxis.set_major_formatter(ticker.FuncFormatter(millions))
    return _save(figure, axis, out / "hauls.png")


def credit_bars(data, out: Path) -> str:
    figure, axis = _figure("Credits change by category (ledger cash flow), credits")
    found = {k: v for k, v in data.credits[0].items() if v}
    bars = axis.barh(list(found), list(found.values()), color=[UP if v > 0 else DOWN for v in found.values()])
    axis.bar_label(bars, [short(v) for v in found.values()], padding=4, color=INK)
    axis.invert_yaxis()
    axis.margins(x=0.12)
    axis.grid(axis="x", color=GRID)
    axis.grid(axis="y", visible=False)
    axis.axvline(0, color=INK, linewidth=0.8)
    axis.xaxis.set_major_formatter(ticker.FuncFormatter(millions))
    return _save(figure, axis, out / "credits.png", legend=False, times=False)


def draw(data, out: Path) -> list[str]:
    found = [profit(data, out),
             lines(data, out, "per_ship_hour", "Net per active ship-hour, credits", "per_ship_hour.png"),
             lines(data, out, "ships", "Ships with a completed trade or haul", "ships.png"),
             credit_bars(data, out)]
    if data.hauls:
        found.append(haul_plan(data, out))
    return found
