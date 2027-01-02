"""How many probes scout the home system (HQ's scout plan: the fewest whose balanced shares keep every market re-read
in time)."""
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation


def scout_count(obs: Observation, _cfg: StartupConfig) -> int:
    return 0 if obs.scouting is None else obs.scouting.probes


def scouting_note(obs: Observation, cfg: StartupConfig) -> str:
    """Why this many scouting probes, for the report."""
    plan = obs.scouting
    markets, probes, longest = (0, 0, 0.0) if plan is None else (plan.markets, plan.probes, plan.rotation_seconds)
    capped = " (capped by scout_probes_max)" if longest > cfg.scout_refresh else ""
    return (f"{markets} markets: {probes} scouting probes, the longest rotation {longest:.0f} s against the "
            f"{cfg.scout_refresh:.0f} s refresh{capped}")
