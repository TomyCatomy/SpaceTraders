"""Sums over the freighters' samples and finished hauls (pure)."""
from datetime import datetime, timedelta

GAP = 600.0  # a longer gap between samples is a script that did not run: not counted


def add_sample(samples: list[tuple[datetime, int]], now: datetime, count: int, keep: float) -> float:
    """Append, drop what is older than `keep` seconds; returns the seconds newly measured with a ship owned."""
    last = samples[-1] if samples else None
    samples.append((now, count))
    since = now - timedelta(seconds=keep + GAP)
    samples[:] = [s for s in samples if s[0] >= since]
    return min((now - last[0]).total_seconds(), GAP) if last and last[1] > 0 else 0.0


def ship_hours(samples: list[tuple[datetime, int]], since: datetime, now: datetime) -> float:
    total = 0.0
    for (at, count), (next_at, _) in zip(samples, [*samples[1:], (now, 0)]):
        end = min(next_at, at + timedelta(seconds=GAP), now)
        total += count * max(0.0, (end - max(at, since)).total_seconds())
    return total / 3600


def profit(hauls: list, since: datetime) -> int:
    """The completed hauls' profit since `since`."""
    return sum(h.actual for h in hauls if h.finished_at > since)


def per_ship_hour(samples: list, hauls: list, window: float, now: datetime) -> float | None:
    """None: no ship-time or no finished haul in the window to judge by."""
    since = now - timedelta(seconds=window)
    hours = ship_hours(samples, since, now)
    if hours <= 0 or not any(h.finished_at > since for h in hauls):
        return None
    return profit(hauls, since) / hours
