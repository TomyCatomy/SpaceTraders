"""The `explore` job: a probe starts the exploration of the systems the gates lead to."""
from datetime import timedelta
from typing import Any

from actors.explore.state import EXPLORE_LEASE, ExploreState
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.scout import is_probe

_PARAMS = ("probe_time_value", "max_probe_price", "probes_per_system", "max_probes", "max_systems", "max_depth",
           "reread_age", "keep_scouting", "handover", "max_spend",
           "spare_after", "claim_order", "goods_reads_per_minute")


def explore_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> ExploreState | None:
    """
    Explore with this probe (and `params["probes"]`, more of ours): see `ExploreState` for the params
    (`probe_time_value`, `max_probe_price`, `probes_per_system`, `max_probes`, `max_systems`, `max_depth`,
    `reread_age`, `keep_scouting`, `spare_after`; `poll` in seconds). Takes only probes, and declines while another
    Explore runs (its lease) or without a cache reader. Better started by hand (`POST /operations` with kind
    `explore`) than by a rule: a rule would start it on the first idle probe.
    """
    if not is_probe(ship) or EXPLORE_LEASE in context.leases or getattr(context.cache, "reader", None) is None:
        return None
    extra = [str(other) for other in params.get("probes") or [] if other != ship.symbol]
    fields = {key: params[key] for key in _PARAMS if params.get(key) is not None}
    poll = {"poll": timedelta(seconds=params["poll"])} if params.get("poll") else {}
    return ExploreState(probes=[ship.symbol, *extra], **fields, **poll)


JOBS.register("explore", explore_job, "explore the systems our gates lead to with probes, buying more at normal "
                                      "prices (params: probes, max_probe_price, probes_per_system, "
                                      "max_probes, max_systems, max_depth, reread_age, keep_scouting, spare_after, "
                                      "poll)",
              wants_context=True)
