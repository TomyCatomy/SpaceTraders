"""A ship is bought only if it earns its price back before the gate is finished, after that before the reset."""
from datetime import timedelta

from support.startup import GATE, config
from support.startup_obs import NOW, observation, pool, progress

from scripts.startup.datarow import DataRow
from scripts.startup.gate_eta import gate_hours_left
from scripts.startup.income import Income
from scripts.startup.payback import horizon, pays_back
from scripts.startup.phases.refill import refill
from scripts.startup.progress import Phase

SHUTTLE = "SHIP_LIGHT_SHUTTLE"


def _run(delivered_per_hour: int, left: int = 800):
    """A run whose gate took `delivered_per_hour` FAB_MATS over the last two hours, `left` still missing."""
    run = progress(Phase.GATE, extraction_started=NOW, mining_started=NOW)
    run.data = [DataRow(at=NOW - timedelta(hours=2), good="FAB_MATS", market="F", remaining=left + 2 *
                        delivered_per_hour)]
    return run


def _obs(left: int = 800, rate: float = 40_000, **kwargs):
    kwargs.setdefault("running", [pool("A-3", "A-4", "A-5", "A-6", "A-7")])
    return observation("FPHHHHH", credits=900_000, gate_needs={"FAB_MATS": left}, income=Income(trade_rate=rate),
                       **kwargs)


def test_the_gate_estimate_follows_the_recent_deliveries():
    cfg = config()
    assert gate_hours_left(_obs(), _run(100), cfg) == 800 / 100 * cfg.eta_caution
    assert gate_hours_left(_obs(), _run(400), cfg) == 800 / 400 * cfg.eta_caution
    unknown = progress(Phase.GATE)
    assert gate_hours_left(_obs(), unknown, cfg) == float("inf")  # nothing delivered yet: no gate limit
    assert horizon(_obs(), unknown, cfg) == cfg.ship_payback_hours


def test_a_ship_that_cannot_pay_back_before_the_gate_is_not_bought():
    cfg, obs = config(), _obs()  # 40,000 measured, 30,000 taken: a 60,000 shuttle needs 2 h
    assert pays_back(60_000, SHUTTLE, obs, _run(100), cfg, measured=True)  # 6 h left
    assert not pays_back(60_000, SHUTTLE, obs, _run(600), cfg, measured=True)  # 1 h left
    assert not pays_back(300_000, SHUTTLE, obs, _run(100), cfg, measured=True)


def test_after_the_gate_the_server_reset_is_the_limit():
    cfg, obs, run = config(), _obs(gate_complete=True), _run(600)
    assert horizon(obs, run, cfg) == cfg.ship_payback_hours
    run.reset_at = NOW + timedelta(hours=1)
    assert horizon(obs, run, cfg) == 1
    assert not pays_back(60_000, SHUTTLE, obs, run, cfg, measured=True)


def test_no_ship_passing_wants_none_so_the_fund_is_dropped():
    obs = _obs(leased={f"A-{n}" for n in range(3, 8)}, gate=GATE)
    far, near = _run(100), _run(600)
    far.pool_size = near.pool_size = 6  # the measured size wants one more
    [wanted] = refill(obs, far, config(), Phase.GATE)
    assert wanted.wants == 60_000
    [refused] = refill(obs, near, config(), Phase.GATE)
    assert refused.waiting and not refused.wants and "pay back" in refused.text
    assert pays_back(60_000, SHUTTLE, obs, _run(100), config())  # the configured fleet: the default rate
