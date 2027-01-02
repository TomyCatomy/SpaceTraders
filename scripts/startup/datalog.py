"""The gate data log: per maker market the supply, activity and price over time, next to the frozen flag."""
from datetime import timedelta

from scripts.startup.config import StartupConfig
from scripts.startup.datarow import DataRow
from scripts.startup.observe import Observation
from scripts.startup.plan import pick_maker
from scripts.startup.progress import Progress

MAX_ROWS = 3000


def data_rows(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[DataRow]:
    """One row per good with a known maker, every `data_every` seconds, only with a plan (None: nothing is due)."""
    last = progress.data[-1].at if progress.data else None
    if progress.plan is None or (last is not None and obs.now - last < timedelta(seconds=cfg.data_every)):
        return []
    rows = []
    for good, makers in obs.makers.items():
        maker = pick_maker(makers)
        if maker is not None:
            rows.append(DataRow(at=obs.now, good=good, market=maker.market, supply=maker.supply,
                                activity=maker.activity, price=maker.price, remaining=(obs.gate_needs or {}).get(good),
                                frozen=progress.frozen))
    return rows


def keep_rows(progress: Progress, rows: list[DataRow]) -> None:
    progress.data = (progress.data + rows)[-MAX_ROWS:]
