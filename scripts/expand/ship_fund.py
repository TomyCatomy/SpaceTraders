"""The expand run's ship fund (`common/earning/ship_fund.py`): the first probe of an exploration if one must be bought,
else the trader `markets/acquire.py` wants (`ExpandProgress.ship_fund`). HQ's fund is taken over as it is found (the
startup run's included): every tick after the gate sets it to that, or removes it."""
from scripts.common.earning.ship_fund import keep_fund, saving_for
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.money import measure
from scripts.expand.progress import ExpandProgress
from scripts.expand.start import seed


def probe_saving(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> int:
    """For the probe a start would buy; 0: none to buy (it runs, was stopped by hand, or a probe is at hand), or
    nothing is earned to save from."""
    stopped = any(o.id == progress.operation_id and o.status == "stopped" for o in look.operations)
    if look.running is not None or stopped or seed(look, progress)[0] is not None:
        return 0
    if cfg.require_earning and measure(look, cfg).rate <= 0:
        return 0
    return saving_for(look.probe_price or cfg.probe_estimate)


async def keep_ship_fund(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> None:
    """Before the tick's purchases are ordered, so they find their money. Never before the gate: the fund is the
    startup run's until then."""
    if look.gate_complete:
        await keep_fund(hq, probe_saving(look, progress, cfg) or progress.ship_fund)
